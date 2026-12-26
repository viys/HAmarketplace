"""Read the hidden developer-mode switch from YAML or the process environment."""

from collections.abc import Mapping
import os

from homeassistant.core import HomeAssistant

from .const import CONF_DEVELOPER, DEVELOPER_ENV, DOMAIN

_TRUE = {"1", "true", "yes", "on"}


def developer_enabled(hass: HomeAssistant | None = None, config: Mapping | None = None) -> bool:
    """Return whether Local ZIP developer tools are allowed on this instance."""
    if os.environ.get(DEVELOPER_ENV, "").strip().lower() in _TRUE:
        return True
    source = config
    if source is None and hass is not None:
        source = hass.data.get(DOMAIN)
    if isinstance(source, Mapping):
        nested = source.get(DOMAIN, source)
        if isinstance(nested, Mapping) and nested.get(CONF_DEVELOPER) is True:
            return True
        if source.get(CONF_DEVELOPER) is True:
            return True
    return False
