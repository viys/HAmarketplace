"""Ensure ZHA custom quirks path exists on disk and in configuration.yaml."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path

from homeassistant.components.zha.const import CONF_CUSTOM_QUIRKS_PATH, DATA_ZHA
from homeassistant.config import load_yaml_config_file
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util.yaml import save_yaml

from .quirk_preflight import QuirkPreflightError, configured_directory, quirk_directory_path

_DEFAULT_NAME = "zha_quirks"
_DIRECTORY_FLAGS = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)


@dataclass(frozen=True)
class QuirksPathEnsureResult:
    """Report the resolved path and whether Home Assistant must restart."""

    path: str
    wrote_yaml: bool
    restart_required: bool


def zha_configured(hass: HomeAssistant) -> bool:
    """Check for an existing ZHA configuration regardless of gateway state."""
    # Disabled entries allow preinstallation, ignored discoveries do not.
    return hass.config_entries.async_has_entries("zha", include_ignore=False, include_disabled=True)


def ensure_quirks_directory(directory: Path) -> Path:
    """Create the configured directory tree without following replaceable symlinks."""
    path = quirk_directory_path(str(directory))
    if path.is_dir():
        return configured_directory(str(path))
    if path.exists():
        raise QuirkPreflightError("quirks_not_configured")
    if not all(hasattr(os, name) for name in ("O_DIRECTORY", "O_NOFOLLOW")):
        raise QuirkPreflightError("target_unavailable")
    handle = None
    try:
        handle = os.open(path.anchor, os.O_RDONLY | os.O_DIRECTORY)
        for component in path.parts[1:]:
            try:
                os.mkdir(component, mode=0o750, dir_fd=handle)
            except FileExistsError:
                pass
            child = os.open(component, _DIRECTORY_FLAGS, dir_fd=handle)
            os.close(handle)
            handle = child
    except OSError as error:
        raise QuirkPreflightError("target_unavailable") from error
    finally:
        if handle is not None:
            os.close(handle)
    return configured_directory(str(path))


def _patch_configuration_yaml(config_file: Path, quirks_path: str) -> bool:
    """Add zha.custom_quirks_path when missing; refuse unsafe YAML shapes."""
    try:
        data = load_yaml_config_file(str(config_file))
    except FileNotFoundError as error:
        raise QuirkPreflightError("quirks_config_unavailable") from error
    except (HomeAssistantError, OSError, ValueError) as error:
        raise QuirkPreflightError("quirks_config_unavailable") from error
    if not isinstance(data, dict):
        raise QuirkPreflightError("quirks_config_unavailable")

    zha = data.get("zha")
    if zha is None:
        data["zha"] = {CONF_CUSTOM_QUIRKS_PATH: quirks_path}
    elif isinstance(zha, dict):
        if CONF_CUSTOM_QUIRKS_PATH in zha:
            return False
        zha[CONF_CUSTOM_QUIRKS_PATH] = quirks_path
    else:
        raise QuirkPreflightError("quirks_config_unavailable")

    try:
        save_yaml(str(config_file), data)
    except OSError as error:
        raise QuirkPreflightError("quirks_config_unavailable") from error
    return True


def ensure_zha_custom_quirks_path(hass: HomeAssistant) -> QuirksPathEnsureResult:
    """Ensure a quirks directory and, when needed, configuration.yaml."""
    zha_data = hass.data.get(DATA_ZHA)
    configured = zha_data.yaml_config.get(CONF_CUSTOM_QUIRKS_PATH) if zha_data is not None else None
    if isinstance(configured, str):
        path = ensure_quirks_directory(Path(configured))
        return QuirksPathEnsureResult(str(path), wrote_yaml=False, restart_required=False)

    default = Path(hass.config.path(_DEFAULT_NAME))
    path = ensure_quirks_directory(default)
    config_file = Path(hass.config.path("configuration.yaml"))
    wrote = _patch_configuration_yaml(config_file, str(path))
    return QuirksPathEnsureResult(str(path), wrote_yaml=wrote, restart_required=True)
