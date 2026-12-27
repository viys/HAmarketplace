"""Schema 1 packaged catalog built in code for Hub tests."""

import json


def _blueprint(name: str) -> dict:
    return {"version": "1.0.0", "import_url": f"blueprints/automation/sonoff/{name}.yaml"}


def _quirk(name: str) -> dict:
    return {
        "version": "1.0.0",
        "download_url": f"quirks/{name}/quirk.py",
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
                "description": "View and edit a weekly schedule for TEST-PANEL.",
                "integrations": ["zha"],
                "version": "1.0.0",
                "download_url": "dashboard/sonoff/test-panel-schedule-card.js",
            },
            "test-valve-card": {
                "title": "Valve Schedule",
                "integrations": ["mqtt"],
                "version": "1.0.0",
                "download_url": "dashboard/sonoff/test-valve-card.js",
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
    """Serialize the sample the same way a packaged catalog is stored."""
    return json.dumps(sample_catalog())


def sample_catalog_bytes() -> bytes:
    """Return the sample as the bytes a packaged catalog would contain."""
    return sample_catalog_text().encode()
