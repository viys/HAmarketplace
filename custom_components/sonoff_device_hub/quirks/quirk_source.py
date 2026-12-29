"""Identify catalog Quirk ids listed on packaged devices."""

from __future__ import annotations

import re

_EXTENSION_ID = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


class QuirkSourceError(ValueError):
    """Safe failure while resolving a quirk id."""


def quirk_extension_id(value: str) -> str:
    """Require a catalog quirk id."""
    if not _EXTENSION_ID.fullmatch(value):
        raise QuirkSourceError("invalid_source_path")
    return value


def quirk_dirs_in_catalog(catalog: dict) -> set[str]:
    """Unique quirk ids listed on catalog devices."""
    return {
        quirk_id
        for device in catalog.get("devices", [])
        for quirk_id in device.get("quirks", [])
    }
