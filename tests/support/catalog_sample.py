"""Schema 1 catalog built in code for Hub tests."""

import json

from custom_components.sonoff_device_hub.runtime.const import (
    DEFAULT_EXTENSIONS_REF,
    DEFAULT_EXTENSIONS_REPOSITORY,
    PAGES_BASE_URL,
)

_BLOB = (
    f"https://github.com/{DEFAULT_EXTENSIONS_REPOSITORY}/blob/{DEFAULT_EXTENSIONS_REF}"
    "/blueprints/automation/sonoff"
)
_PAGES = PAGES_BASE_URL


def _blueprint(name: str) -> dict:
    return {"version": "1.0.0", "import_url": f"{_BLOB}/{name}.yaml"}


def _quirk(name: str) -> dict:
    return {
        "version": "1.0.0",
        "download_url": f"{_PAGES}/quirks/{name}/1.0.0/quirk.py",
    }


def sample_catalog() -> dict:
    """Return one device set covering blueprint, quirk, and card projection."""
    return {
        "schema_version": 1,
        "blueprints": {
            "test_contact_link": _blueprint("test_contact_link"),
            "test_source_link": _blueprint("test_source_link"),
            "test_target_link": _blueprint("test_target_link"),
        },
        "quirks": {
            "test-panel-quirk": _quirk("test-panel-quirk"),
            "test-valve-quirk": _quirk("test-valve-quirk"),
        },
        "dashboard": {
            "test-panel-schedule-card": {
                "title": "TEST-PANEL Weekly Schedule",
                "integrations": ["zha"],
                "version": "1.0.0",
                "download_url": f"{_PAGES}/dashboard/sonoff/test-panel-schedule-card.js",
            },
            "test-valve-card": {
                "title": "Valve Schedule",
                "integrations": ["mqtt"],
                "version": "1.0.0",
                "download_url": "https://github.com/example/test-valve-card/releases/download/v1.0.0/test-valve-card.js",
            },
        },
        "devices": [
            {
                "id": "test-sensor",
                "manufacturer": "SONOFF",
                "model": ["TEST-SENSOR"],
                "match_rules": [{
                    "id": "sensor-zha",
                    "integration": "zha",
                    "predicates": {"manufacturer": "SONOFF", "model": "TEST-SENSOR"},
                }],
                "blueprints": {"test_source_link": ["zha"]},
            },
            {
                "id": "test-panel",
                "manufacturer": "SONOFF",
                "model": ["TEST-PANEL"],
                "match_rules": [
                    {
                        "id": "panel-zha",
                        "integration": "zha",
                        "predicates": {"manufacturer": "SONOFF", "model": "TEST-PANEL"},
                    },
                    {
                        "id": "panel-mqtt",
                        "integration": "mqtt",
                        "predicates": {"manufacturer": "SONOFF", "model_id": "TEST-PANEL"},
                    },
                ],
                "blueprints": {"test_contact_link": ["zha"]},
                "quirks": ["test-panel-quirk"],
                "dashboard": ["test-panel-schedule-card"],
            },
            {
                "id": "test-valve",
                "manufacturer": "SONOFF",
                "model": ["TEST-VALVE"],
                "match_rules": [
                    {
                        "id": "valve-zha",
                        "integration": "zha",
                        "predicates": {"manufacturer": "SONOFF", "model": "TEST-VALVE"},
                    },
                    {
                        "id": "valve-mqtt",
                        "integration": "mqtt",
                        "predicates": {"manufacturer": "SONOFF", "model_id": "TEST-VALVE"},
                    },
                ],
                "blueprints": {"test_target_link": ["zha"]},
                "quirks": ["test-valve-quirk"],
                "dashboard": ["test-valve-card"],
            },
        ],
    }


def sample_catalog_text() -> str:
    """Serialize the sample the same way a pasted catalog is stored."""
    return json.dumps(sample_catalog())


def sample_catalog_bytes() -> bytes:
    """Return the sample as the bytes a catalog file would contain."""
    return sample_catalog_text().encode()
