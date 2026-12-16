"""Serve the built module and register the entry-owned admin panel."""

from hashlib import sha256
from pathlib import Path

from homeassistant.components import frontend, panel_custom
from homeassistant.components.http import StaticPathConfig
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryError

from ..runtime.const import DOMAIN, NAME

PANEL_PATH = "sonoff-device-hub"
MODULE_PATH = Path(__file__).parents[1] / "frontend" / "panel.js"
MODULE_URL = f"/{PANEL_PATH}/panel.js"
STATIC_REGISTERED = f"{DOMAIN}_static_registered"


async def async_setup_panel(hass: HomeAssistant, version: str) -> None:
    """Verify the module and register the panel, rolling back on failure."""
    # Read only the packaged module and keep filesystem work off the HA loop.
    try:
        module = await hass.async_add_executor_job(MODULE_PATH.read_bytes)
    except OSError:
        # The original exception can expose the installation path in HA logs.
        raise ConfigEntryError(
            "Cannot read frontend/panel.js. Build and reinstall the local package."
        ) from None
    if not module:
        raise ConfigEntryError(
            "frontend/panel.js is empty. Build and reinstall the local package."
        )

    # A static file route is process-scoped and serves only this file.
    if STATIC_REGISTERED not in hass.data:
        try:
            await hass.http.async_register_static_paths(
                [StaticPathConfig(MODULE_URL, str(MODULE_PATH), False)]
            )
        except Exception:
            raise ConfigEntryError("Could not serve the Sonoff Device Hub panel.") from None
        hass.data[STATIC_REGISTERED] = True

    # Preserve a pre-existing panel if another integration owns the path.
    if PANEL_PATH in hass.data.get(frontend.DATA_PANELS, {}):
        raise ConfigEntryError(f"Panel path {PANEL_PATH} is already registered")

    try:
        await panel_custom.async_register_panel(
            hass,
            PANEL_PATH,
            PANEL_PATH,
            sidebar_title=NAME,
            sidebar_icon="mdi:hub",
            module_url=f"{MODULE_URL}?v={version}-{sha256(module).hexdigest()}",
            require_admin=True,
            config_panel_domain=DOMAIN,
        )
    except Exception:
        # HA can add the panel before registration finishes.
        frontend.async_remove_panel(hass, PANEL_PATH, warn_if_unknown=False)
        raise ConfigEntryError(
            "Could not register the Sonoff Device Hub panel."
        ) from None
