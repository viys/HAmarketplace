"""Configure the local Device Hub and extensions source overrides."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers.selector import TextSelector, TextSelectorConfig

from .runtime.const import (
    CONF_CATALOG_FILE,
    CONF_CATALOG_INSTALL,
    CONF_CATALOG_LOCAL_DIGEST,
    CONF_CATALOG_MODE,
    CONF_CATALOG_FAKE_IP,
    CONF_CATALOG_URL,
    DOMAIN,
    NAME,
)
from .catalog.registry_schema import CatalogError


class DeviceHubConfigFlow(ConfigFlow, domain=DOMAIN):
    """Create the single local entry."""

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Create the singleton entry using the official Catalog."""
        if self._async_current_entries():
            return self.async_abort(reason="already_configured")
        await self.async_set_unique_id(DOMAIN)
        if user_input is not None:
            return self.async_create_entry(title=NAME, data={}, options={CONF_CATALOG_MODE: "official"})
        return self.async_show_form(step_id="user", data_schema=vol.Schema({}))

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Expose the same settings as the Hub panel through HA options."""
        return DeviceHubOptionsFlow(config_entry)


class DeviceHubOptionsFlow(OptionsFlow):
    """Select one validated catalog source."""

    def __init__(self, entry: ConfigEntry) -> None:
        self._entry = entry

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Validate the target before saving options and reloading the entry."""
        errors: dict[str, str] = {}
        registry = getattr(getattr(self._entry, "runtime_data", None), "registry", None)
        selected = self._entry.options.get(CONF_CATALOG_MODE, "official")
        url = self._entry.options.get(CONF_CATALOG_URL, "")
        allowed = self._entry.options.get(CONF_CATALOG_INSTALL, False)
        if user_input is not None:
            selected = user_input["catalog_source"]
            url = user_input.get(CONF_CATALOG_URL, "").strip()
            allowed = user_input.get(CONF_CATALOG_INSTALL, False)
            try:
                if registry is None:
                    raise CatalogError("not_ready")
                pasted = (user_input.get("catalog_json") or None) if selected == "local" else None
                async with registry.mutation_lock:
                    await registry.async_select(selected, url, pasted, allowed,
                                                allow_fake_ip=user_input.get(CONF_CATALOG_FAKE_IP, False))
            except CatalogError as error:
                errors["base"] = str(error)
            except (OSError, RuntimeError):
                errors["base"] = "artifact_unavailable"
            else:
                options = {key: value for key, value in self._entry.options.items()
                           if key not in {CONF_CATALOG_FILE, CONF_CATALOG_LOCAL_DIGEST}}
                options.update(registry.source_options())
                return self.async_create_entry(title="", data=options)
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema({
                vol.Required("catalog_source", default="official" if selected == "package" else selected): vol.In(["official", "custom", "local"]),
                vol.Optional(CONF_CATALOG_URL, default=url): TextSelector(),
                vol.Optional("catalog_json"): TextSelector(TextSelectorConfig(multiline=True)),
                vol.Optional(CONF_CATALOG_FAKE_IP, default=self._entry.options.get(CONF_CATALOG_FAKE_IP, False)): bool,
                vol.Optional(CONF_CATALOG_INSTALL, default=allowed): bool,
            }),
            errors=errors,
        )
