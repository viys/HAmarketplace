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
            "door_window_link_tp_wgzba": _blueprint("door_window_link_tp_wgzba"),
            "remote_source_link_snzb02dr2": _blueprint("remote_source_link_snzb02dr2"),
            "trv_target_temperature_link_tp_wgzba": _blueprint("trv_target_temperature_link_tp_wgzba"),
        },
        "quirks": {
            "tp-wgzba-quirk": _quirk("tp-wgzba-quirk"),
            "trv-zbl-quirk": _quirk("trv-zbl-quirk"),
        },
        "dashboard": {
            "tp-wgzba-schedule-card": {
                "title": "TP-WGZBA Weekly Schedule",
                "integrations": ["zha"],
                "version": "1.0.0",
                "download_url": f"{_PAGES}/dashboard/sonoff/tp-wgzba-schedule-card.js",
            },
            "trv-schedule-card": {
                "title": "TRV Schedule",
                "integrations": ["mqtt"],
                "version": "1.0.0",
                "download_url": "https://github.com/ifi-smarthome/trv-schedule-card/releases/download/v1.0.0/trv-schedule-card.js",
            },
        },
        "devices": [
            {
                "id": "snzb-02dr2",
                "manufacturer": "SONOFF",
                "model": "SNZB-02DR2",
                "match_rules": [{
                    "id": "snzb-zha",
                    "integration": "zha",
                    "predicates": {"manufacturer": "SONOFF", "model": "SNZB-02DR2"},
                }],
                "blueprints": {"remote_source_link_snzb02dr2": ["zha"]},
            },
            {
                "id": "tp-wgzba",
                "manufacturer": "SONOFF",
                "model": "TP-WGZBA",
                "match_rules": [
                    {
                        "id": "tp-zha",
                        "integration": "zha",
                        "predicates": {"manufacturer": "SONOFF", "model": "TP-WGZBA"},
                    },
                    {
                        "id": "tp-mqtt",
                        "integration": "mqtt",
                        "predicates": {"manufacturer": "SONOFF", "model_id": "TP-WGZBA"},
                    },
                ],
                "blueprints": {"door_window_link_tp_wgzba": ["zha"]},
                "quirks": ["tp-wgzba-quirk"],
                "dashboard": ["tp-wgzba-schedule-card"],
            },
            {
                "id": "trv-zbl",
                "manufacturer": "SONOFF",
                "model": "TRV-ZBL",
                "match_rules": [
                    {
                        "id": "trv-zha",
                        "integration": "zha",
                        "predicates": {"manufacturer": "SONOFF", "model": "TRV-ZBL"},
                    },
                    {
                        "id": "trv-mqtt",
                        "integration": "mqtt",
                        "predicates": {"manufacturer": "SONOFF", "model_id": "TRV-ZBL"},
                    },
                ],
                "blueprints": {"trv_target_temperature_link_tp_wgzba": ["zha"]},
                "quirks": ["trv-zbl-quirk"],
                "dashboard": ["trv-schedule-card"],
            },
        ],
    }


def sample_catalog_text() -> str:
    """Serialize the sample the same way a pasted catalog is stored."""
    return json.dumps(sample_catalog())


def sample_catalog_bytes() -> bytes:
    """Return the sample as the bytes a catalog file would contain."""
    return sample_catalog_text().encode()
