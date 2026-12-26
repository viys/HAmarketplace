"""Configure the local Device Hub."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult

from .runtime.const import DOMAIN, NAME


class DeviceHubConfigFlow(ConfigFlow, domain=DOMAIN):
    """Create the single local entry."""

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Create the singleton entry using the bundled Catalog."""
        if self._async_current_entries():
            return self.async_abort(reason="already_configured")
        await self.async_set_unique_id(DOMAIN)
        if user_input is not None:
            return self.async_create_entry(title=NAME, data={}, options={"catalog_mode": "bundled"})
        return self.async_show_form(step_id="user", data_schema=vol.Schema({}))
