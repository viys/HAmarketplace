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


def validate_catalog(document: dict) -> dict:
    """Validate the only catalog protocol. schema_version is 1."""
    if not isinstance(document, dict) or document.get("schema_version") != 1:
        raise ValueError("unsupported catalog schema")
    return _validate_catalog(document)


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


def _valid_blueprint_import(url: str, key: str) -> bool:
    """Accept a repository blob link or the fixed Pages copy of one blueprint."""
    parsed = urlsplit(url)
    host = parsed.hostname or ""
    name = re.escape(key)
    if host == "github.com":
        return re.fullmatch(
            rf"/[A-Za-z0-9][A-Za-z0-9-]{{0,38}}/[A-Za-z0-9][A-Za-z0-9._-]{{0,99}}/blob/.+/{name}\.yaml",
            parsed.path,
        ) is not None
    # Production copies live at a fixed GitHub Pages path. The version stays in the catalog.
    return host.endswith(".github.io") and re.fullmatch(
        rf"(?:/[^/]+)*/blueprints/(?:[^/]+/)+{name}\.yaml", parsed.path,
    ) is not None


def validate_package_catalog(document: dict) -> dict:
    """Accept only canonical archive members, never URLs supplied by a package."""
    # Keep this entry point separate from remote and pasted catalogs.
    return _validate_catalog(document, package=True)


def _validate_catalog(document: dict, *, package: bool = False) -> dict:
    """Check a schema 1 document and adapt card keys for Hub consumers."""
    schema = json.loads(Path(__file__).with_name("catalog.schema.json").read_bytes())
    if package:
        # The schema is private to this call. Check exact paths against IDs below.
        defs = schema["$defs"]
        defs["device"]["properties"]["image"].pop("pattern")
        for kind, field in (("blueprintVersion", "import_url"), ("quirkVersion", "download_url"),
                            ("card", "download_url")):
            defs[kind]["properties"][field] = {"type": "string"}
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
        if package:
            if not IMAGE_PATH.fullmatch(image):
                raise ValueError("invalid package image")
        elif not urlsplit(validate_public_url(image)).path.lower().endswith(".png"):
            raise ValueError("invalid device image URL")
    for ids in ([device["id"] for device in devices], [rule["id"] for device in devices for rule in device["match_rules"]]):
        if len(ids) != len(set(ids)):
            raise ValueError("duplicate catalog identity")
    for kind in ("blueprints", "quirks", "dashboard"):
        refs = {ref for device in devices for ref in device.get(kind, [])}
        if refs != document[kind].keys():
            raise ValueError(f"unmatched {kind} references: {sorted(refs ^ document[kind].keys())}")
        for key, entry in document[kind].items():
            url = entry["import_url" if kind == "blueprints" else "download_url"]
            if package:
                paths = {
                    "blueprints": (f"blueprints/automation/sonoff/{key}.yaml",),
                    "quirks": (f"quirks/{key}/quirk.py",),
                    "dashboard": (f"dashboard/upstream/{key}.js", f"dashboard/sonoff/{key}.js"),
                }
                if not entry["version"] or url not in paths[kind]:
                    raise ValueError(f"invalid package resource: {key}")
                continue
            if url is None:
                if entry["version"] is not None:
                    raise ValueError(f"missing download URL: {key}")
                continue
            validate_public_url(url)
            path = urlsplit(url).path
            if kind == "blueprints" and not _valid_blueprint_import(url, key):
                raise ValueError(f"invalid Blueprint import URL: {key}")
            if kind == "quirks" and not path.endswith(".py"):
                raise ValueError(f"invalid Quirk download URL: {key}")
            if kind == "dashboard" and (entry["version"] is None or not re.fullmatch(
                r"[a-z0-9][a-z0-9._-]{0,95}\.js", path.rsplit("/", 1)[-1],
            )):
                raise ValueError(f"invalid card download URL: {key}")
    return {**document, "dashboard": [{"id": key, **value} for key, value in document["dashboard"].items()]}
