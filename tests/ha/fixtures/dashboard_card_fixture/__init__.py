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
    card_id, card, asset, integration = await hass.async_add_executor_job(_read_fixture, root)
    model = "TEST-PANEL"
    model_id = model if integration == "mqtt" else None
    model_field = "model_id" if model_id else "model"
    devices = [
        LocalDevice(device_id, f"Fixture {device_id}", "SONOFF", model, model_id, integration)
        for device_id in ("one", "two")
    ]
    mode = {"revision": 1, "bad": False}
    updated = asset + b"\n// isolated second release\n"
    device = {
        "id": "test-panel", "manufacturer": "SONOFF", "model": [model],
        "match_rules": [{"id": "fixture-panel", "integration": integration,
                         "predicates": {"manufacturer": "SONOFF", model_field: model}}],
        "blueprints": {}, "quirks": [], "dashboard": [card_id],
    }
    major = int(card["version"].split(".")[0])

    async def fetch_catalog_data(_url, **kwargs):
        """Return a current schema catalog with a controlled upgrade."""
        version = card["version"] if mode["revision"] == 1 else f"{major + 1}.0.0"
        url = f"https://example.com/dashboard/sonoff/{card_id}.js"
        catalog = {
            "schema_version": 1, "devices": [device], "blueprints": {}, "quirks": {},
            "dashboard": {card_id: {**card, "version": version, "download_url": url}},
        }
        return registry.Response(200, body=json.dumps(catalog).encode())

    async def resolve_live(selected):
        """Replace just the remote download with the packaged asset or a test upgrade."""
        raw = asset if mode["revision"] == 1 else updated
        return {
            "tag": selected["version"], "sha256": sha256(raw).hexdigest(),
            # Exercise the Hub's real integrity check after the journal is saved.
            "raw": raw + b"\n// damaged fixture\n" if mode["bad"] else raw,
            "asset": f"{card_id}.js", "sequence": 1, "withdrawn": False,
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
        devices = catalog["devices"]
        cards = {key: card for key, card in catalog["dashboard"].items()
                 if card["download_url"].startswith("dashboard/sonoff/")}
    else:
        package = None
        devices = yaml.safe_load((root / "devices.yaml").read_bytes()).values()
        cards = yaml.safe_load((root / "catalog.yaml").read_bytes())["sonoff"]

    # Choose one real binding independently of the simulated model.
    for device in devices:
        platforms = {rule["integration"] for rule in device.get("match_rules", [])}
        if not platforms:
            platforms = set(device.get("integrations", ["zha"]))
        for key in device.get("dashboard", []):
            if key not in cards:
                continue
            source = cards[key]
            integration = next((kind for kind in source["integrations"] if kind in platforms), None)
            if integration:
                card = {field: source[field] for field in ("title", "integrations", "version")}
                if package is not None:
                    raw = package.read(source["download_url"])
                else:
                    raw = (root / "sonoff" / source.get("asset", f"{key}.js")).read_bytes()
                return key, card, raw, integration
    raise ValueError("Dashboard acceptance requires a SONOFF card bound to a compatible device")
