"""Supply isolated fixture devices, assets, and state for Dashboard acceptance."""

from hashlib import sha256
import json
from pathlib import Path

from homeassistant.components import websocket_api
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

    def fixture_package():
        """Build one extensions ZIP whose card bytes follow the fixture revision."""
        from io import BytesIO
        from zipfile import ZipFile, ZipInfo
        from custom_components.sonoff_device_hub.catalog.local_package import parse_package

        version = card["version"] if mode["revision"] == 1 else f"{major + 1}.0.0"
        path = f"dashboard/sonoff/{card_id}.js"
        catalog = {
            "schema_version": 1, "devices": [device], "blueprints": {}, "quirks": {},
            "dashboard": {card_id: {**card, "version": version, "download_url": path}},
        }
        raw = asset if mode["revision"] == 1 else updated
        output = BytesIO()
        with ZipFile(output, "w") as archive:
            archive.writestr(ZipInfo("catalog.json"), json.dumps(catalog))
            archive.writestr(ZipInfo(path), raw)
        return parse_package(output.getvalue())

    async def resolve_live(selected):
        """Replace just the remote download with the packaged asset or a test upgrade."""
        raw = asset if mode["revision"] == 1 else updated
        return {
            "tag": selected["version"], "sha256": sha256(raw).hexdigest(),
            # Exercise the Hub's real integrity check after the journal is saved.
            "raw": raw + b"\n// damaged fixture\n" if mode["bad"] else raw,
            "asset": f"{card_id}.js", "sequence": 1, "withdrawn": False,
        }

    async def reload_fixture_catalog():
        """Publish the current fixture revision into the live Hub catalog."""
        from custom_components.sonoff_device_hub.runtime.runtime import active_runtime

        runtime = active_runtime(hass)
        if runtime is None:
            return
        await load_fixture_catalog(runtime.registry)
        await runtime.async_catalog_changed()

    @websocket_api.websocket_command(p.All(p.Schema({
        "type": "dashboard_card_fixture/control",
        "revision": int, "bad": bool,
    }, required=True)))
    @websocket_api.require_admin
    @websocket_api.async_response
    async def control(_hass, connection, msg):
        """Change fixture inputs and reload the test catalog without a Hub refresh command."""
        mode.update(revision=msg["revision"], bad=msg["bad"])
        await reload_fixture_catalog()
        connection.send_result(msg["id"])

    async def load_fixture_catalog(target):
        """Serve the fixture catalog through the bundled-catalog restore path."""
        from datetime import UTC, datetime
        from custom_components.sonoff_device_hub.catalog.registry import CachedCatalog
        from custom_components.sonoff_device_hub.catalog.registry_schema import validate_catalog_bundle

        package = fixture_package()
        target.catalog = CachedCatalog(
            package.wire, validate_catalog_bundle(package.wire), None, datetime.now(UTC), {},
        )
        target.mode = "bundled"
        target.allow_install = True
        target.package = package
        target.outcome = "updated"
        target.error = None

    async def restore_fixture(target, _options):
        """Ignore saved source options and load the fixture catalog."""
        await load_fixture_catalog(target)

    # Install test transports before the only test config entry is created.
    registry.Registry.async_load_bundled = load_fixture_catalog
    registry.Registry.async_restore_source = restore_fixture
    runtime.read_inventory = lambda _hass, **_kwargs: (devices, 0)
    dashboard_cards.resolve_candidate = resolve_live
    websocket_api.async_register_command(hass, control)
    return True


def _read_fixture(root: Path):
    """Read only the SONOFF module from a supplied package or the working tree."""
    from custom_components.sonoff_device_hub.catalog.card_header import parse_card_header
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
        devices = [yaml.safe_load(path.read_bytes()) | {"id": path.stem}
                   for path in sorted((root / "devices").glob("*.yaml"))]
        cards = {}
        for device in devices:
            for key, value in (device.get("dashboard") or {}).items():
                if not isinstance(value, list):
                    continue
                header = parse_card_header(root / "sonoff" / f"{key}.js")
                cards[key] = {**header, "integrations": value, "asset": f"{key}.js"}

    # Choose one real binding independently of the simulated model.
    for device in devices:
        platforms = {rule["integration"] for rule in device.get("match_rules", [])}
        if not platforms:
            platforms = set(device.get("integrations", ["zha"]))
        dashboard = device.get("dashboard") or []
        keys = dashboard if isinstance(dashboard, list) else list(dashboard)
        for key in keys:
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
