"""Provide both native integration diagnostics and a narrow Hub download."""

from datetime import UTC, datetime
import json

from aiohttp import web
from homeassistant.components import http
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .runtime.runtime import API_VERSION, Runtime, active_runtime


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry[Runtime],
) -> dict:
    """Give HA's native administrator-only diagnostics the Hub-owned payload."""
    runtime = active_runtime(hass)
    if runtime is None or runtime is not getattr(entry, "runtime_data", None):
        return {"schema_version": 1, "api_version": API_VERSION, "readiness": "not_ready"}
    return await runtime.async_diagnostics()


class HubDiagnosticsView(http.HomeAssistantView):
    """Download only Hub diagnostics with existing HA authentication."""

    url = "/api/sonoff_device_hub/diagnostics"
    name = "api:sonoff_device_hub:diagnostics"

    @http.require_admin
    async def get(self, request: web.Request) -> web.Response:
        """Authorize, generate bounded JSON and send a safe filename."""
        hass = request.app[http.KEY_HASS]
        runtime = active_runtime(hass)
        if runtime is None:
            return web.Response(status=404)
        payload = await runtime.async_diagnostics()
        if active_runtime(hass) is not runtime:
            return web.Response(status=404)

        # HA's native endpoint wraps these data with system and other component
        # metadata. This route deliberately sends only the Hub's allowlist.
        timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        return web.Response(
            body=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            content_type="application/json", charset="utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="sonoff-device-hub-diagnostics-{timestamp}.json"',
                "Cache-Control": "no-store",
            },
        )
