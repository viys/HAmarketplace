"""Shared contract for the generated Extensions catalog."""

import json
from datetime import datetime
from ipaddress import ip_address
from pathlib import Path
import re
from struct import unpack_from
from urllib.parse import unquote, urlsplit
from zlib import crc32

from jsonschema import Draft202012Validator

IMAGE_PATH = re.compile(r"devices/images/[a-z0-9][a-z0-9_-]{0,95}\.png")
MAX_IMAGE = 1024 * 1024


def validate_png(raw: bytes) -> None:
    """Bound static PNGs and reject truncated or damaged chunks without decoding pixels."""
    if not 45 <= len(raw) <= MAX_IMAGE or not raw.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"):
        raise ValueError("invalid device image")
    width, height = unpack_from(">II", raw, 16)
    if not 0 < width <= 2048 or not 0 < height <= 2048:
        raise ValueError("invalid image dimensions")
    offset, pixels = 8, False
    while offset + 12 <= len(raw):
        size, kind = unpack_from(">I4s", raw, offset)
        end = offset + 8 + size
        if end + 4 > len(raw) or crc32(raw[offset + 4:end]) != unpack_from(">I", raw, end)[0]:
            raise ValueError("damaged device image")
        offset = end + 4
        if kind == b"acTL":
            raise ValueError("animated device image")
        if kind == b"IDAT" and size:
            pixels = True
        if kind == b"IEND":
            if pixels and not size and offset == len(raw):
                return
            break
    raise ValueError("incomplete device image")


def unique_json_object(pairs: list[tuple[str, object]]) -> dict:
    """Decode JSON objects while rejecting repeated keys in published baselines."""
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate JSON key")
    return result


def validate_public_url(url: str) -> str:
    """Validate the public HTTPS URL syntax before any network resolution."""
    if any(char.isspace() or ord(char) < 32 for char in url) or "\\" in url:
        raise ValueError("invalid public HTTPS URL")
    parsed = urlsplit(url)
    host = parsed.hostname
    if (parsed.scheme != "https" or not host or parsed.username is not None or parsed.password is not None
            or parsed.fragment or parsed.port not in (None, 443) or host.endswith(".")
            or not parsed.path.startswith("/") or any(part in {".", ".."} for part in unquote(parsed.path).split("/"))):
        raise ValueError("invalid public HTTPS URL")
    try:
        address = ip_address(host)
    except ValueError:
        if not re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]*", host):
            raise ValueError("invalid public hostname") from None
        if host.endswith((".local", ".localhost", ".internal")):
            raise ValueError("invalid public hostname") from None
    else:
        if not address.is_global or address.is_multicast:
            raise ValueError("non-public address")
    return url


def validate_package_catalog(document: dict, *, ignore_unknown: bool = False) -> dict:
    """Accept only canonical archive members, never URLs supplied by a package."""
    if not isinstance(document, dict) or document.get("schema_version") != 1:
        raise ValueError("unsupported catalog schema")
    return _validate_catalog(document, ignore_unknown=ignore_unknown)


def _resolve_schema(schema: dict, defs: dict) -> dict:
    """Follow local $ref links until the concrete schema node is reached."""
    while isinstance(schema, dict) and "$ref" in schema:
        schema = defs[schema["$ref"].rsplit("/", 1)[-1]]
    return schema


def _without_unknown(schema: dict, value, defs: dict):
    """Drop undeclared object keys while keeping declared maps and arrays."""
    schema = _resolve_schema(schema, defs)
    # Predicates combine object properties with anyOf required-field branches.
    if "anyOf" in schema and "type" not in schema and "properties" not in schema:
        for option in schema["anyOf"]:
            resolved = _resolve_schema(option, defs)
            expected = resolved.get("type")
            if expected == "null" and value is None:
                return None
            if expected == "string" and isinstance(value, str):
                return value
            if expected == "object" and isinstance(value, dict):
                return _without_unknown(resolved, value, defs)
            if expected == "array" and isinstance(value, list):
                return _without_unknown(resolved, value, defs)
        return value
    kind = schema.get("type")
    if kind == "object" and isinstance(value, dict):
        properties = schema.get("properties") or {}
        additional = schema.get("additionalProperties", True)
        cleaned = {}
        for key, item in value.items():
            if key in properties:
                cleaned[key] = _without_unknown(properties[key], item, defs)
            elif additional is False:
                continue
            elif isinstance(additional, dict):
                cleaned[key] = _without_unknown(additional, item, defs)
            else:
                cleaned[key] = item
        return cleaned
    if kind == "array" and isinstance(value, list) and "items" in schema:
        return [_without_unknown(schema["items"], item, defs) for item in value]
    return value


def _validate_catalog(document: dict, *, ignore_unknown: bool = False) -> dict:
    """Check a schema 1 document and adapt card keys for Hub consumers."""
    schema = json.loads(Path(__file__).with_name("catalog.schema.json").read_bytes())
    if ignore_unknown:
        # Hub readers keep known fields and ignore later additive catalog keys.
        document = _without_unknown(schema, document, schema["$defs"])
    Draft202012Validator(schema).validate(document)
    if "built_at" in document:
        datetime.strptime(document["built_at"], "%Y-%m-%dT%H:%M:%SZ")
    devices = document["devices"]
    owners = {}
    for device in devices:
        # Reject identical matches across products before discovery can become ambiguous.
        for rule in device["match_rules"]:
            identity = (rule["integration"], tuple(sorted(rule["predicates"].items())))
            if owners.setdefault(identity, device["id"]) != device["id"]:
                raise ValueError(f"duplicate device match: {owners[identity]} and {device['id']}")
        integrations = {rule["integration"] for rule in device["match_rules"]}
        if len(device["model"]) > 1:
            # All variants share the same extensions, including Quirk preflight targets.
            for kind in integrations:
                field = "model_id" if kind == "mqtt" else "model"
                targets = {r["predicates"].get(field) for r in device["match_rules"] if r["integration"] == kind}
                if targets != set(device["model"]):
                    raise ValueError(f"{device['id']}: incomplete {kind} model matches")
        for key, platforms in device["blueprints"].items():
            if not integrations.issuperset(platforms):
                raise ValueError(f"{device['id']}/{key}: unsupported blueprint integration")
        if "image" not in device:
            continue
        image = device["image"]
        if not IMAGE_PATH.fullmatch(image):
            raise ValueError("invalid package image")
    for ids in ([device["id"] for device in devices], [rule["id"] for device in devices for rule in device["match_rules"]]):
        if len(ids) != len(set(ids)):
            raise ValueError("duplicate catalog identity")
    for kind in ("blueprints", "quirks", "dashboard"):
        refs = {ref for device in devices for ref in device.get(kind, [])}
        if refs != document[kind].keys():
            raise ValueError(f"unmatched {kind} references: {sorted(refs ^ document[kind].keys())}")
        for key, entry in document[kind].items():
            url = entry["import_url" if kind == "blueprints" else "download_url"]
            paths = {
                "blueprints": f"blueprints/automation/sonoff/{key}.yaml",
                "quirks": f"quirks/{key}/quirk.py",
                "dashboard": f"dashboard/sonoff/{key}.js",
            }
            if not entry["version"] or url != paths[kind]:
                raise ValueError(f"invalid package resource: {key}")
    return {**document, "dashboard": [{"id": key, **value} for key, value in document["dashboard"].items()]}
