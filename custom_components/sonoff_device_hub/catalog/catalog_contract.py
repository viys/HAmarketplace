"""Shared contract for the generated Extensions catalog."""

import json
from ipaddress import ip_address
from pathlib import Path
import re
from urllib.parse import unquote, urlsplit

from jsonschema import Draft202012Validator


def local_card_version(raw: bytes) -> str:
    """Read exactly one version comment from a first-party JavaScript module."""
    comments = re.findall(rb"(?m)^[ \t]*//[ \t]*sonoff_version:[ \t]*([^\r\n]*)", raw)
    if (len(comments) != 1 or not raw.startswith(b"// sonoff_version:")
            or not re.fullmatch(rb"[0-9]+\.[0-9]+\.[0-9]+", comments[0].strip())):
        raise ValueError("expected one // sonoff_version: X.Y.Z comment")
    return comments[0].strip().decode("ascii")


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


def _validate_catalog(document: dict) -> dict:
    """Check a schema 1 document and adapt card keys for Hub consumers."""
    schema = json.loads(Path(__file__).with_name("catalog.schema.json").read_bytes())
    Draft202012Validator(schema).validate(document)
    devices = document["devices"]
    for ids in ([device["id"] for device in devices], [rule["id"] for device in devices for rule in device["match_rules"]]):
        if len(ids) != len(set(ids)):
            raise ValueError("duplicate catalog identity")
    for kind in ("blueprints", "quirks", "dashboard"):
        refs = {ref for device in devices for ref in device.get(kind, [])}
        if refs != document[kind].keys():
            raise ValueError(f"unmatched {kind} references: {sorted(refs ^ document[kind].keys())}")
        for key, entry in document[kind].items():
            url = entry["import_url" if kind == "blueprints" else "download_url"]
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
