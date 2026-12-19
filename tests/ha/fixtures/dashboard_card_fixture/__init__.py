"""Supply isolated fixture devices, assets, and state for Dashboard acceptance."""

from hashlib import sha256
import json
from pathlib import Path

from homeassistant.components import websocket_api
from homeassistant.core import callback
import probatio as p
import yaml


async def async_setup(hass, config):
    """Replace network and physical-device access inside the disposable test host."""
    from custom_components.sonoff_device_hub.runtime import runtime
    from custom_components.sonoff_device_hub.cards import dashboard_cards
    from custom_components.sonoff_device_hub.catalog import registry
    from custom_components.sonoff_device_hub.runtime.discovery import LocalDevice

    root = Path(hass.config.path("dashboard-fixture"))
    card, asset = await hass.async_add_executor_job(_read_fixture, root)
    devices = [
        LocalDevice(device_id, f"Fixture {device_id}", "SONOFF", "SWV-ZF2", None, "zha")
        for device_id in ("one", "two")
    ]
    mode = {"revision": 1, "bad": False}
    updated = asset + b"\n// isolated second release\n"
    device = {
        "id": "swv-zf2", "manufacturer": "SONOFF", "model": "SWV-ZF2",
        "match_rules": [{"id": "zha-swv-zf2", "integration": "zha",
                         "predicates": {"manufacturer": "SONOFF", "model": "SWV-ZF2"}}],
        "blueprints": [], "quirks": [], "dashboard": ["swv-schedule"],
    }
    major = int(card["version"].split(".")[0])

    async def fetch_catalog_data(_url, **kwargs):
        """Return a current schema catalog with a controlled upgrade."""
        version = card["version"] if mode["revision"] == 1 else f"{major + 1}.0.0"
        url = "https://example.com/dashboard/sonoff/swv-schedule.js"
        catalog = {
            "schema_version": 1, "devices": [device], "blueprints": {}, "quirks": {},
            "dashboard": {"swv-schedule": {**card, "version": version, "download_url": url}},
        }
        return registry.Response(200, body=json.dumps(catalog).encode())

    async def resolve_live(selected):
        """Replace just the remote download with the packaged asset or a test upgrade."""
        raw = asset if mode["revision"] == 1 else updated
        return {
            "tag": selected["version"], "sha256": sha256(raw).hexdigest(),
            # Exercise the Hub's real integrity check after the journal is saved.
            "raw": raw + b"\n// damaged fixture\n" if mode["bad"] else raw,
            "asset": "swv-schedule.js", "sequence": 1, "withdrawn": False,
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

    # Install test transports before the only test config entry is created.
    registry._fetch_json = fetch_catalog_data
    runtime.read_inventory = lambda _hass: (devices, 0)
    dashboard_cards.resolve_candidate = resolve_live
    websocket_api.async_register_command(hass, control)
    return True


def _read_fixture(root: Path):
    """Read only the SONOFF module from a supplied package or the working tree."""
    from custom_components.sonoff_device_hub.catalog.local_package import parse_package

    archive = root / "source.zip"
    if archive.exists():
        package = parse_package(archive.read_bytes())
        catalog = json.loads(package.wire)
        device = next(item for item in catalog["devices"] if item["id"] == "swv-zf2")
        if "swv-schedule" not in device["dashboard"]:
            raise ValueError("Missing SWV-ZF2 schedule card binding")
        card = catalog["dashboard"]["swv-schedule"]
        return card, package.read(card["download_url"])

    source = yaml.safe_load((root / "catalog.yaml").read_bytes())["sonoff"]["swv-schedule"]
    card = {key: source[key] for key in ("title", "integrations", "version")}
    return card, (root / "swv-schedule.js").read_bytes()
