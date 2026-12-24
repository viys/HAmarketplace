"""Set up the read-only Device Hub panel and its entry-owned state."""

import asyncio
import logging

from homeassistant.components import frontend
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.start import async_at_started
from homeassistant.exceptions import ConfigEntryError
from homeassistant.loader import async_get_integration

from .runtime.const import CONF_CATALOG_INSTALL, CONF_CATALOG_LOCAL_DIGEST, CONF_CATALOG_MODE, CONF_CATALOG_URL, DOMAIN
from .blueprints.blueprint_journal import JournalError
from .diagnostics import HubDiagnosticsView
from .catalog.extensions_source import ExtensionsSource
from .panel.panel import PANEL_PATH, async_setup_panel
from .runtime.runtime import Runtime
from .panel.websocket import DeviceImageView, PackageUploadView, register_commands

type HubEntry = ConfigEntry[Runtime]
_LOGGER = logging.getLogger(__name__)
# Container DNS is often down for the first request. These waits stay off the setup path.
_STARTUP_REFRESH_DELAYS = (5, 10, 20, 40)


def _refresh_unreachable(status: dict) -> bool:
    """True when this attempt did not reach the catalog host."""
    return status.get("outcome") == "error" and status.get("safe_error") in {"offline", "timeout"}


async def _refresh_until_reachable(refresh, sleep=asyncio.sleep) -> dict:
    """Retry a startup refresh only while the catalog host cannot be contacted.

    A schema or cache error is final. The last valid catalog stays in place
    until a later attempt replaces it.
    """
    status = await refresh()
    for delay in _STARTUP_REFRESH_DELAYS:
        if not _refresh_unreachable(status):
            return status
        await sleep(delay)
        status = await refresh()
    return status


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Register authenticated routes and commands once per HA process."""
    register_commands(hass)
    hass.http.register_view(HubDiagnosticsView)
    hass.http.register_view(DeviceImageView)
    hass.http.register_view(PackageUploadView)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: HubEntry) -> bool:
    """Load the last valid catalog and activate the entry-owned panel."""
    # Also defend against multiple entries restored from an existing config.
    if hass.config_entries.async_entries(DOMAIN)[0] is not entry:
        raise ConfigEntryError("Only one Sonoff Device Hub entry is supported")

    integration = await async_get_integration(hass, DOMAIN)
    version = str(integration.version)
    source = ExtensionsSource.from_entry()
    runtime = Runtime(
        hass, version, source, catalog_file="", catalog_mode=entry.options.get(CONF_CATALOG_MODE, "official"),
        catalog_url=entry.options.get(CONF_CATALOG_URL, ""),
        catalog_install=entry.options.get(CONF_CATALOG_INSTALL, False),
    )
    await runtime.registry.async_restore_source(entry.options)
    # A crash between replacing the cache and saving options must not grant trust to new pasted bytes.
    if runtime.registry.mode == "local" and (
        runtime.registry.catalog is None
        or runtime.registry.catalog.digest != entry.options.get(CONF_CATALOG_LOCAL_DIGEST)
    ):
        runtime.registry.allow_install = False
    await runtime.cards.async_load()
    try:
        await runtime.blueprints.journal.async_load()
    except JournalError:
        # Read-only discovery remains available if the mutation journal is unusable.
        runtime.events.record("blueprint_failure", error="journal_unavailable")
    await runtime.async_init_quirks()
    await runtime.async_catalog_changed()
    try:
        await async_setup_panel(hass, version)
    except ConfigEntryError as error:
        # Panel setup reports fixed messages. Prevent HA from logging a traceback.
        _LOGGER.error("%s", error)
        return False
    entry.runtime_data = runtime
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    runtime.events.record("setup")

    async def _startup_refresh() -> None:
        """Refresh catalog and load the quirk journal; artifacts download on Install."""
        had_quirks = runtime.quirks is not None
        await _refresh_until_reachable(runtime.registry.async_refresh)
        await runtime.async_init_quirks()
        # The refresh already compared versions. Repeat only if the journal just became readable.
        if runtime.quirks is not None and not had_quirks:
            await runtime.async_refresh_extension_updates()

        @callback
        def _start_notifications(_: HomeAssistant) -> None:
            """Wait for HA device setup before consuming new associations."""
            # A delayed startup must not resurrect an unloaded runtime.
            if getattr(entry, "runtime_data", None) is runtime:
                runtime.notifications.start(entry)

        entry.async_on_unload(async_at_started(hass, _start_notifications))

    entry.async_create_background_task(hass, _startup_refresh(), "Sonoff Device Hub startup refresh")
    return True


async def _async_update_listener(hass: HomeAssistant, entry: HubEntry) -> None:
    """Reload external option updates after an in-place panel switch is persisted."""
    registry = entry.runtime_data.registry
    if (entry.options.get(CONF_CATALOG_MODE, "official") == registry.mode
            and entry.options.get(CONF_CATALOG_URL, "") == registry.url
            and (registry.mode == "official" or entry.options.get(CONF_CATALOG_INSTALL, False) == registry.allow_install)):
        return
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: HubEntry) -> bool:
    """Clear entry-owned state before taking the panel out of service."""
    # A failed setup may be unloaded after its panel was already rolled back.
    if hasattr(entry, "runtime_data"):
        runtime = entry.runtime_data
        del entry.runtime_data
        await runtime.notifications.async_close()
        frontend.async_remove_panel(hass, PANEL_PATH, warn_if_unknown=False)
        await runtime.cards.async_close()
        await runtime.blueprints.async_close()
        await runtime.registry.async_close()
        runtime.events.record("unload")
    return True
