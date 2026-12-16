"""Supply isolated fixture devices, assets, and state for Dashboard acceptance."""

from hashlib import sha256
import json
from pathlib import Path

from homeassistant.components import websocket_api
from homeassistant.core import callback
import probatio as p


async def async_setup(hass, config):
    """Replace network and physical-device access inside the disposable test host."""
    from custom_components.sonoff_device_hub import runtime
    from custom_components.sonoff_device_hub.cards import dashboard_cards
    from custom_components.sonoff_device_hub.cards.card_asset import CardError
    from custom_components.sonoff_device_hub.catalog import registry
    from custom_components.sonoff_device_hub.runtime.const import (
        DEFAULT_EXTENSIONS_REF,
        DEFAULT_EXTENSIONS_REPOSITORY,
    )
    from custom_components.sonoff_device_hub.runtime.discovery import LocalDevice

    root = Path(hass.config.path("dashboard-fixture"))
    card, device, asset = await hass.async_add_executor_job(_read_fixture, root)
    device = {**device, "dashboard": ["trv-schedule-card"]}
    devices = [
        LocalDevice(device_id, f"Fixture {device_id}", "SONOFF", "Radiator valve", "TRV-ZBL", "mqtt")
        for device_id in ("one", "two")
    ]
    mode = {"revision": 1, "bad": False}
    updated = asset + b"\n// isolated second release\n"
    first_digest = sha256(asset).hexdigest()
    second_digest = sha256(updated).hexdigest()

    async def fetch_catalog_data(_url, *, etag=None):
        """Return one schema 1 catalog. Card bytes change with the fixture control."""
        del etag
        blueprints = {}
        blueprint_ids = []
        for relative in device.get("blueprints") or []:
            name = str(relative).replace("\\", "/").rsplit("/", 1)[-1]
            if name.endswith(".yaml"):
                name = name[:-5]
            elif name.endswith(".yml"):
                name = name[:-4]
            blueprint_ids.append(name)
            blueprints[name] = {
                "version": "1.0.0",
                "import_url": (
                    f"https://github.com/{DEFAULT_EXTENSIONS_REPOSITORY}/blob/"
                    f"{DEFAULT_EXTENSIONS_REF}/blueprints/{relative}"
                ),
            }
        quirks = {}
        quirk_ids = []
        for quirk_id in device.get("quirks") or []:
            text = str(quirk_id)
            if "/" in text:
                publisher, _, name = text.replace("_", "-").partition("/")
                text = f"{publisher}.{name}"
            quirk_ids.append(text)
            quirks[text] = {
                "version": "1.0.0",
                "download_url": f"https://example.com/quirks/{text}/1.0.0/quirk.py",
            }
        catalog = {
            "schema_version": 1,
            "devices": [{
                "id": device["id"],
                "manufacturer": device.get("manufacturer", "SONOFF"),
                "model": device.get("model", "TRV-ZBL"),
                "match_rules": device.get("match_rules") or [{
                    "id": "fixture-mqtt",
                    "integration": "mqtt",
                    "predicates": {"manufacturer": "SONOFF", "model_id": device.get("model", "TRV-ZBL")},
                }],
                "blueprints": blueprint_ids,
                "dashboard": ["trv-schedule-card"],
                "quirks": quirk_ids,
            }],
            "blueprints": blueprints,
            "quirks": quirks,
            "dashboard": {
                "trv-schedule-card": {
                    "title": card.get("title", "TRV schedule"),
                    "integrations": card.get("integrations") or ["mqtt"],
                    "version": card.get("version"),
                    "download_url": card.get("download_url") or (
                        "https://github.com/owner/test-card/releases/download/v1.0.0/trv-schedule-card.js"
                    ),
                },
            },
        }
        return registry.Response(200, body=json.dumps(catalog).encode())

    async def resolve_live(_card):
        """Supply tip bytes the way Hub would after following latest Release."""
        if mode["bad"]:
            raise CardError("card_digest_mismatch")
        if mode["revision"] == 1:
            raw, tag = asset, "fixture-v1"
        else:
            raw, tag = updated, "fixture-v2"
        return {
            "tag": tag,
            "sha256": sha256(raw).hexdigest(),
            "asset": "trv-schedule-card.js",
            "raw": raw,
            "sequence": 1,
            "withdrawn": False,
        }

    @websocket_api.websocket_command(p.All(p.Schema({
        "type": "dashboard_card_fixture/control",
        "revision": int, "bad": bool,
    }, required=True)))
    @websocket_api.require_admin
    @callback
    def control(_hass, connection, msg):
        """Change fixture inputs without exposing a test path in Hub itself."""
        mode.update(revision=msg["revision"], bad=msg["bad"])
        connection.send_result(msg["id"])

    async def set_value(call):
        """Record a browser's actual HA service call as disposable fixture state."""
        for entity_id in [call.data["entity_id"]]:
            assert entity_id.startswith("text.fixture_valve_weekly_schedule_")
            hass.states.async_set(entity_id, call.data["value"])

    # Install test transports before the only test config entry is created.
    registry._fetch_json = fetch_catalog_data
    runtime.read_inventory = lambda _hass: (devices, 0)
    dashboard_cards.resolve_candidate = resolve_live
    websocket_api.async_register_command(hass, control)
    hass.states.async_set("climate.fixture_valve", "auto")
    for day in ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"):
        hass.states.async_set(f"text.fixture_valve_weekly_schedule_{day}", "00:00/16 06:00/20")
    hass.services.async_register("text", "set_value", set_value)
    # Touch digests so unused-variable lint stays quiet in packaging scans.
    del first_digest, second_digest
    return True


def _read_fixture(root: Path):
    """Load the reviewed card metadata, device binding, and release asset."""
    return (
        json.loads((root / "card.json").read_text(encoding="utf-8")),
        json.loads((root / "device.json").read_bytes()),
        (root / "trv-schedule-card.js").read_bytes(),
    )
