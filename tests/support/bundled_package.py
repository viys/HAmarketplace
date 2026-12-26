"""Build a small extensions ZIP that Hub can load as its bundled catalog."""

import json
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile, ZipInfo

from custom_components.sonoff_device_hub.catalog.local_package import parse_package

BLUEPRINT = Path("tests/fixtures/blueprints/v1.yaml")
KEY = "test_contact_link"
PATH = f"blueprints/automation/sonoff/{KEY}.yaml"


def bundled_package_bytes(*, version: str = "1.0.0", change: bytes = b"") -> bytes:
    """Return one verified package with a fictional device and Blueprint."""
    raw = BLUEPRINT.read_bytes().replace(b"version: 1.0.0", f"version: {version}".encode()) + change
    document = {
        "schema_version": 1,
        "built_at": "2025-01-01T00:00:00Z",
        "devices": [{
            "id": "demo",
            "manufacturer": "SONOFF",
            "model": ["X"],
            "blueprints": {KEY: ["zha"]},
            "quirks": [],
            "match_rules": [{
                "id": "demo",
                "integration": "zha",
                "predicates": {"manufacturer": "SONOFF", "model": "X"},
            }],
        }],
        "dashboard": {},
        "quirks": {},
        "blueprints": {KEY: {"version": version, "import_url": PATH}},
    }
    output = BytesIO()
    with ZipFile(output, "w") as archive:
        archive.writestr(ZipInfo("catalog.json"), json.dumps(document))
        archive.writestr(ZipInfo(PATH), raw)
    blob = output.getvalue()
    parse_package(blob)
    return blob


def write_bundled_package(path: Path, **kwargs) -> Path:
    """Write the fixture archive to the path Hub reads at startup."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(bundled_package_bytes(**kwargs))
    return path
