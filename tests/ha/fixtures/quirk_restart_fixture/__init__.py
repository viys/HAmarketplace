"""Exercise the real HA Store and ZHA resolver with no gateway or radio."""

from hashlib import sha256
from pathlib import Path
from unittest.mock import Mock
from uuid import uuid4

import voluptuous as vol
from homeassistant.components import websocket_api
from zha.quirks import DEVICE_REGISTRY, QUIRK_REGISTRY_ENTRY_ATTR
from zhaquirks import setup
from zigpy.device import ZigbeeDevice
from zigpy.types import EUI64, NWK
from zigpy.zcl.clusters.general import Ota

from custom_components.sonoff_device_hub import registry
from custom_components.sonoff_device_hub.quirks.quirk_ha import QuirkObservation, cached_target
from custom_components.sonoff_device_hub.quirks.quirk_lifecycle import QuirkLifecycle, ReviewedQuirk, ReviewedQuirkBinding
from custom_components.sonoff_device_hub.runtime.runtime import active_runtime

_EXTENSION = "test-sonoff.c3-restart"
_DEVICE = "fixture-c3"
_MODEL = "HUB-C3-RESTART-FIXTURE"


async def async_setup(hass, config):
    """Recreate a bare Zigpy device on each HA boot and apply the native registry."""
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
    raw_target = cached_target(bare)
    # Follow the native Zigpy startup sequence that snapshots before applying transforms.
    bare.original_signature = bare.get_signature()
    active = DEVICE_REGISTRY.resolve(bare)
    if active.original_signature is None:
        active.original_signature = bare.original_signature
    boot = uuid4().hex

    def observe(_device_id):
        """Supply real registry selection and activation while emulating the gateway lookup."""
        selected = DEVICE_REGISTRY.match_entry(active)
        applied = getattr(active, QUIRK_REGISTRY_ENTRY_ATTR, None)
        return QuirkObservation(
            cached_target(active), str(directory),
            selected.source.file if selected else None, applied.source.file if applied else None,
        )

    def candidate(revision):
        """Generate a local inert Quirk that adds a different test cluster each revision."""
        local_bytes = (
            "from zhaquirks.builder import QuirkBuilder\n"
            f'QuirkBuilder("SONOFF", "{_MODEL}").adds({0xFC10 + revision}).add_to_registry()\n'
        ).encode()
        pinned = sha256(local_bytes).hexdigest()
        return ReviewedQuirk(_EXTENSION, f"{revision:x}" * 40, revision, pinned, pinned, len(local_bytes), local_bytes,
                             raw_target)

    manager = QuirkLifecycle(hass, observe, Path(hass.config.path("fixture-built-in")))
    await manager.async_load()

    async def offline_catalog(_etag):
        """Prevent the isolated Hub entry from reading a live catalog."""
        raise OSError("synthetic offline")

    @websocket_api.websocket_command({"type": "quirk_restart_fixture/status"})
    @websocket_api.require_admin
    def fixture_status(_host, connection, msg):
        """Expose only synthetic native boot and cluster evidence."""
        connection.send_result(msg["id"], {
            "boot": boot, "clusters": sorted(active.endpoints[1].in_clusters),
        })

    @websocket_api.websocket_command({"type": "quirk_restart_fixture/select", vol.Required("revision"): vol.In((1, 2))})
    @websocket_api.require_admin
    def fixture_select(host, connection, msg):
        """Supply the current inert candidate without adding install actions to the fixture."""
        runtime = active_runtime(host)
        if runtime is None or _DEVICE in runtime.reviewed_quirks:
            connection.send_error(msg["id"], "not_ready", "Fixture Hub entry is unavailable")
            return
        runtime.attach_reviewed_quirk(ReviewedQuirkBinding(manager, _DEVICE, candidate(msg["revision"])))
        connection.send_result(msg["id"], True)

    registry.fetch_catalog = offline_catalog
    websocket_api.async_register_command(hass, fixture_status)
    websocket_api.async_register_command(hass, fixture_select)
    return True
