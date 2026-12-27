"""Helpers for the single catalog protocol and its install identifiers."""

from __future__ import annotations

import json
import re

from jsonschema import ValidationError


MAX_BODY = 1024 * 1024
MAX_DEPTH = 20
SHA256 = re.compile(r"[a-f0-9]{64}")
_SEMVER = re.compile(r"^\d+\.\d+\.\d+$")
GIT_COMMIT = re.compile(r"[a-f0-9]{40}(?:[a-f0-9]{24})?")
MAX_SEQUENCE = 9007199254740991
_DEVICE_ID = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_BLUEPRINT_ID = re.compile(r"^[a-z0-9]+(?:_[a-z0-9]+)*$")


class CatalogError(ValueError):
    """A registry rejection carrying only a predefined error code."""


def _object(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise CatalogError("duplicate_key")
        result[key] = value
    return result


def _reject_number(_value: str) -> None:
    raise CatalogError("invalid_json")


def _check_depth(text: str) -> None:
    depth = 0
    quoted = escaped = False
    for char in text:
        if quoted:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted = True
        elif char in "[{":
            depth += 1
            if depth > MAX_DEPTH:
                raise CatalogError("too_deep")
        elif char in "]}":
            depth -= 1
            if depth < 0:
                raise CatalogError("invalid_json")


def card_id_from_ref(ref: str) -> str:
    """Require a catalog card id."""
    if not _DEVICE_ID.fullmatch(ref):
        raise CatalogError("invalid_schema")
    return ref


def numeric_version(value: str) -> tuple[int, int, int]:
    major, minor, patch = value.split(".")
    return int(major), int(minor), int(patch)


def is_semver(value: str) -> bool:
    """Return whether a string is a plain ``major.minor.patch`` SemVer label."""
    return bool(_SEMVER.fullmatch(value))


def semver_update_available(installed: str | None, available: str | None) -> bool:
    """Offer an update when catalog SemVer is strictly newer than the installed SemVer."""
    if installed is None or available is None or not is_semver(installed) or not is_semver(available):
        return False
    return numeric_version(available) > numeric_version(installed)


def quirk_version_segment(version: str) -> str:
    """Normalize a SemVer label for a Python module filename segment."""
    if not is_semver(version):
        raise CatalogError("invalid_schema")
    return version.replace(".", "_")


def catalog_blueprint_version(catalog: dict | None, extension_id: str) -> str | None:
    """Read the cached catalog SemVer for a blueprint stem id."""
    if not catalog:
        return None
    entry = (catalog.get("blueprints") or {}).get(extension_id)
    if not isinstance(entry, dict):
        return None
    version = entry.get("version")
    return version if isinstance(version, str) and is_semver(version) else None


def catalog_quirk_version(catalog: dict | None, extension_id: str) -> str | None:
    """Read the cached catalog SemVer for a quirk extension id."""
    if not catalog:
        return None
    entry = (catalog.get("quirks") or {}).get(extension_id)
    if not isinstance(entry, dict):
        return None
    version = entry.get("version")
    return version if isinstance(version, str) and is_semver(version) else None


def catalog_card_version(catalog: dict | None, card_id: str) -> str | None:
    """Read the cached catalog SemVer for a dashboard card id."""
    if not catalog:
        return None
    for card in catalog.get("dashboard") or ():
        if card.get("id") == card_id:
            version = card.get("version")
            return version if isinstance(version, str) and is_semver(version) else None
    return None


def quirk_update_available(installed_version: str | None, available_version: str | None) -> bool:
    """Offer a quirk update from SemVer comparison only."""
    return semver_update_available(installed_version, available_version)


def blueprint_id(value: str) -> str:
    """Require a catalog blueprint id."""
    if not _BLUEPRINT_ID.fullmatch(value):
        raise CatalogError("invalid_schema")
    return value


# Canonical model labels keyed by compact alnum form (tp_wgzba / tpwgzba / TP-WGZBA → tpwgzba).
_KNOWN_MODELS = {
    "tpwgzba": "TP-WGZBA",
    "trvzbl": "TRV-ZBL",
    "trvzbt": "TRV-ZBT",
    "trvzb": "TRVZB",
    "snzb02dr2": "SNZB-02DR2",
    "snzb02ul": "SNZB-02UL",
    "snzb03pr2": "SNZB-03PR2",
}


def _compact_model(value: str) -> str:
    """Normalize model / stem fragments for equality (ignore case, -, _)."""
    return re.sub(r"[^a-z0-9]", "", value.lower())


def humanize_blueprint(relative: str, models: list[str] | None = None) -> str:
    """Local title from the YAML stem; preserve matched model ids (no network fetch)."""
    stem = blueprint_id(relative)
    labels = dict(_KNOWN_MODELS)
    for model in models or ():
        if isinstance(model, str) and model.strip():
            labels[_compact_model(model)] = model.strip()
    parts = stem.split("_")
    for length in range(min(4, len(parts)), 0, -1):
        chunk = "".join(parts[-length:])
        label = labels.get(_compact_model(chunk))
        if label is None:
            continue
        head = " ".join(parts[:-length]).strip().title()
        return f"{head} {label}".strip() if head else label
    return stem.replace("_", " ").strip().title()


def _decode(raw: bytes) -> dict:
    if len(raw) > MAX_BODY:
        raise CatalogError("too_large")
    try:
        text = raw.decode("utf-8")
        _check_depth(text)
        data = json.loads(text, object_pairs_hook=_object, parse_float=_reject_number,
                          parse_constant=_reject_number)
        json.dumps(data, ensure_ascii=False).encode("utf-8")
    except (UnicodeError, json.JSONDecodeError, RecursionError):
        raise CatalogError("invalid_json") from None
    except ValueError as error:
        if isinstance(error, CatalogError):
            raise
        raise CatalogError("invalid_json") from None
    return data


def validate_catalog_bundle(raw: bytes) -> dict:
    """Decode and validate a packaged catalog using the shared wire contract."""
    from .catalog_contract import validate_package_catalog

    try:
        document = _decode(raw)
        if isinstance(document, dict):
            document.pop("revision", None)
        return validate_package_catalog(document, ignore_unknown=True)
    except CatalogError:
        raise
    except (ValueError, ValidationError) as error:
        raise CatalogError("invalid_schema") from error
