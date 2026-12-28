"""Exercise the real HA Store and ZHA resolver with no gateway or radio."""

import json
from pathlib import Path
from types import MappingProxyType
from unittest.mock import Mock
from uuid import uuid4

import probatio as p
from homeassistant.config_entries import ConfigEntry, ConfigEntryDisabler
from homeassistant.core import callback
from homeassistant.components import websocket_api
from zha.quirks import DEVICE_REGISTRY
from zhaquirks import setup
from zigpy.device import ZigbeeDevice
from zigpy.types import EUI64, NWK
from zigpy.zcl.clusters.general import Ota

from custom_components.sonoff_device_hub.catalog import registry
from custom_components.sonoff_device_hub.runtime import runtime

_EXTENSION = "fixture-c3"
_MODEL = "HUB-C3-RESTART-FIXTURE"


async def async_setup(hass, config):
    """Recreate a bare Zigpy device on each HA boot and apply the native registry."""
    # A disabled entry supports preinstallation without ever opening a radio.
    if not hass.config_entries.async_has_entries("zha", include_ignore=False, include_disabled=True):
        await hass.config_entries.async_add(ConfigEntry(
            domain="zha", title="Fixture radio", source="user", unique_id="fixture-radio",
            version=1, minor_version=1, data={}, options={}, disabled_by=ConfigEntryDisabler.USER,
            discovery_keys=MappingProxyType({}), subentries_data=(),
        ))
    directory = Path(hass.config.path("c3-quirks"))
    await hass.async_add_executor_job(setup, str(directory))
    bare = ZigbeeDevice(Mock(), EUI64.convert("00:00:00:00:00:00:00:03"), NWK(0x4321))
    bare.manufacturer = "SONOFF"
    bare.model = _MODEL
    endpoint = bare.add_endpoint(1)
    endpoint.profile_id = 260
    endpoint.device_type = 0
    endpoint.add_input_cluster(0)
    ota = endpoint.add_output_cluster(Ota.cluster_id)
    ota.update_attribute(Ota.AttributeDefs.current_file_version.id, 1)
    # Follow the native Zigpy startup sequence that snapshots before applying transforms.
    bare.original_signature = bare.get_signature()
    active = DEVICE_REGISTRY.resolve(bare)
    if active.original_signature is None:
        active.original_signature = bare.original_signature
    boot = uuid4().hex

    def current_revision() -> int:
        """Offer a newer catalog only after the installed module changes the native device."""
        return 2 if len(active.endpoints[1].in_clusters) > 1 else 1

    def quirk_bytes(version: int) -> bytes:
        """Return one inert Quirk script for the requested catalog revision."""
        return (
            "from zhaquirks.builder import QuirkBuilder\n"
            f'QuirkBuilder("SONOFF", "{_MODEL}").adds({0xFC10 + version}).add_to_registry()\n'
        ).encode()

    def fixture_package():
        """Build one extensions ZIP for the current native Quirk revision."""
        from io import BytesIO
        from zipfile import ZipFile, ZipInfo
        from custom_components.sonoff_device_hub.catalog.local_package import parse_package

        path = f"quirks/{_EXTENSION}/quirk.py"
        catalog = {
            "schema_version": 1, "blueprints": {}, "dashboard": {},
            "devices": [{
                "id": "fixture", "manufacturer": "SONOFF", "model": [_MODEL],
                "blueprints": {}, "dashboard": [], "quirks": [_EXTENSION],
                "match_rules": [{"id": "zha-fixture", "integration": "zha",
                                 "predicates": {"manufacturer": "SONOFF", "model": _MODEL}}],
            }],
            "quirks": {_EXTENSION: {"version": f"{current_revision()}.0.0", "download_url": path}},
        }
        output = BytesIO()
        with ZipFile(output, "w") as archive:
            archive.writestr(ZipInfo("catalog.json"), json.dumps(catalog))
            archive.writestr(ZipInfo(path), quirk_bytes(current_revision()))
        return parse_package(output.getvalue())

    async def offline_quirk(extension_id, entry, **kwargs):
        """Use inert local bytes while exercising the Hub's real registration checks and journal."""
        assert extension_id == _EXTENSION
        version = int(entry["version"].split(".")[0])
        return extension_id, quirk_bytes(version)

    async def reload_fixture_catalog():
        """Publish the current fixture revision into a Hub entry that already restored."""
        from custom_components.sonoff_device_hub.runtime.runtime import active_runtime

        live = active_runtime(hass)
        if live is None:
            return
        await load_fixture_catalog(live.registry)
        await live.async_catalog_changed()

    @websocket_api.websocket_command(p.All(p.Schema({"type": "quirk_restart_fixture/status"}, required=True)))
    @websocket_api.require_admin
    @callback
    def fixture_status(_host, connection, msg):
        """Expose only synthetic native boot and cluster evidence."""
        connection.send_result(msg["id"], {
            "boot": boot, "clusters": sorted(active.endpoints[1].in_clusters),
        })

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

    registry.Registry.async_load_bundled = load_fixture_catalog
    registry.Registry.async_restore_source = restore_fixture
    runtime.fetch_published_quirk = offline_quirk
    websocket_api.async_register_command(hass, fixture_status)
    # A restart can restore the Hub entry before this fixture patches the registry.
    await reload_fixture_catalog()

    @callback
    def _reload_after_start(_event):
        """Catch a Hub restore that finished while this fixture was still starting."""
        hass.async_create_task(reload_fixture_catalog())

    hass.bus.async_listen_once("homeassistant_started", _reload_after_start)
    return True
