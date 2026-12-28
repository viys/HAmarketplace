"""Bridge Hub blueprint import to Home Assistant's native URL import APIs."""

from __future__ import annotations

from pathlib import Path
from posixpath import normpath
from urllib.parse import unquote, urlsplit

from homeassistant.components.automation import automations_with_blueprint
from homeassistant.components.automation.config import async_validate_config_item
from homeassistant.components.automation.helpers import async_get_blueprints
from homeassistant.components.blueprint import Blueprint, BlueprintInputs
from homeassistant.components.blueprint.errors import BlueprintException, BlueprintInUse, FailedToLoad, FileAlreadyExists
from homeassistant.components.blueprint.importer import ImportedBlueprint, fetch_blueprint_from_url
from homeassistant.config import async_hass_config_yaml, config_per_platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
import probatio


def native_blueprint_path(url: str, *, package: bool = False) -> str | None:
    """Return the automation path Home Assistant assigns to one packaged import URL.

    Hub publishes Blueprint YAML at ``/local/sonoff_device_hub/blueprints/<id>.yaml``.
    Home Assistant stores that file under the instance host folder.
    """
    if not package:
        return None
    parsed = urlsplit(url.strip())
    host = (parsed.hostname or "").lower()
    parts = [unquote(part) for part in parsed.path.split("/") if part]
    if (
        parsed.scheme not in {"http", "https"} or not host or not parts
        or not parsed.path.startswith("/local/sonoff_device_hub/blueprints/")
        or any(part in {".", ".."} for part in parts)
    ):
        return None
    return _yaml_path(host, parts[-1])


def _yaml_path(folder: str, filename: str) -> str | None:
    """Match Home Assistant's suggested stem, then the Hub's ``.yaml`` suffix."""
    stem = filename.removesuffix(".yaml")
    if not folder or not stem or stem.endswith(".yaml"):
        return None
    return f"{folder}/{stem}.yaml"


class BlueprintHAError(ValueError):
    """A fixed code for native validation, reference or visibility errors."""


class BlueprintHA:
    """Use native schema/cache/import and include disabled YAML references."""

    def __init__(self, hass: HomeAssistant) -> None:
        """Keep a reference to the local HA instance only."""
        self.hass = hass

    async def async_fetch(self, url: str) -> ImportedBlueprint:
        """Fetch and validate a blueprint URL the same way Settings → Import does."""
        try:
            imported = await fetch_blueprint_from_url(self.hass, url)
        except HomeAssistantError as error:
            raise BlueprintHAError("artifact_unavailable") from error
        if imported is None:
            raise BlueprintHAError("unsafe_artifact_source")
        domain = imported.blueprint.metadata.get("domain")
        if domain != "automation":
            raise BlueprintHAError("verification_failed")
        return imported

    async def async_exists(self, path: str) -> bool:
        """Return whether the automation blueprint is already visible to HA."""
        blueprints = async_get_blueprints(self.hass)
        try:
            await blueprints.async_get_blueprint(path)
        except FailedToLoad:
            return False
        except (BlueprintException, HomeAssistantError):
            raise BlueprintHAError("verification_failed") from None
        return True

    async def async_import(self, url: str, *, allow_override: bool = True, expected_path: str | None = None) -> dict:
        """Import like Settings: fetch URL, then save as ``<suggested>.yaml``."""
        imported = await self.async_fetch(url)
        # Match ``blueprint/save``: always persist with a ``.yaml`` suffix.
        path = imported.suggested_filename
        if not path.endswith(".yaml"):
            path = f"{path}.yaml"
        if expected_path is not None and path != expected_path:
            raise BlueprintHAError("target_changed")
        exists = await self.async_exists(path)
        if exists:
            await self.async_validate_references(path, imported.blueprint)
        blueprints = async_get_blueprints(self.hass)
        try:
            overridden = await blueprints.async_add_blueprint(
                imported.blueprint, path, allow_override=allow_override,
            )
        except FileAlreadyExists as error:
            raise BlueprintHAError("ownership_conflict") from error
        except OSError as error:
            raise BlueprintHAError("target_unavailable") from error
        return {
            "path": path,
            "source_url": url,
            "exists": exists,
            "overridden": bool(overridden),
            "raw_data": imported.raw_data,
        }

    async def async_remove(self, path: str) -> None:
        """Remove one automation blueprint through HA's native manager."""
        blueprints = async_get_blueprints(self.hass)
        try:
            await blueprints.async_remove_blueprint(path)
        except BlueprintInUse as error:
            raise BlueprintHAError("blueprint_in_use") from error
        except (BlueprintException, HomeAssistantError, OSError):
            raise BlueprintHAError("verification_failed") from None

    async def async_references(self, path: str) -> list[dict]:
        """Read merged HA configuration to find loaded and unloaded references."""
        try:
            config = await async_hass_config_yaml(self.hass)
        except (OSError, HomeAssistantError):
            raise BlueprintHAError("references_unavailable") from None
        references = []
        root = self.hass.config.path("blueprints", "automation")
        expected = normpath(str(Path(root) / path))
        for _, item in config_per_platform(config, "automation"):
            if not isinstance(item, dict) or "use_blueprint" not in item:
                continue
            reference = item["use_blueprint"]
            if not isinstance(reference, dict) or not isinstance(reference.get("path"), str):
                raise BlueprintHAError("references_unavailable")
            if normpath(str(Path(root) / reference["path"])) == expected:
                references.append(item)
        return references

    async def async_validate_references(self, path: str, blueprint: Blueprint) -> int:
        """Substitute the candidate into every existing reference before applying."""
        references = await self.async_references(path)
        try:
            for item in references:
                inputs = BlueprintInputs(blueprint, item)
                inputs.validate()
                if await async_validate_config_item(self.hass, "automation", inputs.async_substitute()) is None:
                    raise BlueprintHAError("incompatible_inputs")
        except (KeyError, TypeError, HomeAssistantError, probatio.Invalid):
            raise BlueprintHAError("incompatible_inputs") from None
        return len(references)

    def active_references(self, path: str) -> frozenset[str]:
        """Retain active entity IDs locally for post-reload identity validation."""
        return frozenset(automations_with_blueprint(self.hass, path))

    async def async_verify(self, path: str, *, present: bool, active: frozenset[str]) -> None:
        """Reset HA's blueprint cache, verify visibility and reload existing users."""
        blueprints = async_get_blueprints(self.hass)
        await blueprints.async_reset_cache()
        try:
            if present:
                await blueprints.async_get_blueprint(path)
            if active:
                await self.hass.services.async_call("automation", "reload", blocking=True)
                if self.active_references(path) != active:
                    raise BlueprintHAError("verification_failed")
        except (BlueprintException, HomeAssistantError):
            raise BlueprintHAError("verification_failed") from None
