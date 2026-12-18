"""Bridge Hub blueprint import to Home Assistant's native URL import APIs."""

from __future__ import annotations

from pathlib import Path
from posixpath import normpath
import re
from urllib.parse import unquote, urlsplit

from homeassistant.components.automation import automations_with_blueprint
from homeassistant.components.automation.config import async_validate_config_item
from homeassistant.components.automation.helpers import async_get_blueprints
from homeassistant.components.blueprint import Blueprint, BlueprintInputs
from homeassistant.components.blueprint.errors import BlueprintException, BlueprintInUse, FailedToLoad, FileAlreadyExists
from homeassistant.components.blueprint.importer import ImportedBlueprint, fetch_blueprint_from_url
from homeassistant.components.blueprint.models import Blueprint as BlueprintModel
from homeassistant.components.blueprint.schemas import BLUEPRINT_SCHEMA
from homeassistant.config import async_hass_config_yaml, config_per_platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import yaml as yaml_util
import probatio

_GITHUB_BLOB = re.compile(
    r"^https://github\.com/(?P<repo>[^/]+/[^/]+)/blob/(?P<ref>[^/]+)/(?P<path>.+)$"
)
_GITHUB_RAW = re.compile(
    r"^https://raw\.githubusercontent\.com/(?P<repo>[^/]+/[^/]+)/(?P<ref>[^/]+)/(?P<path>.+)$"
)
_HA_WEBSITE = re.compile(r"[a-z0-9-]+\.home-assistant\.io")


def native_blueprint_path(url: str, *, package: bool = False) -> str | None:
    """Return the automation path Home Assistant assigns to one import URL.

    A GitHub blob or raw address uses the repository owner in that address.
    Any other HTTPS address, including GitHub Pages, uses the URL host.
    The filename is the last segment of the address. Gist and community
    topic addresses are named from a network response, so they have no path here.
    """
    parsed = urlsplit(url.strip())
    host = (parsed.hostname or "").lower()
    local = parsed.path.startswith("/local/sonoff_device_hub/blueprints/")
    parts = [unquote(part) for part in parsed.path.split("/") if part]
    # Package mode is the only source that may install from the Hub's public folder.
    if local and not package:
        return None
    if (
        (parsed.scheme != "https" and not (package and parsed.scheme == "http" and local)) or not host or not parts
        or any(part in {".", ".."} for part in parts)
        or host in {"gist.github.com", "community.home-assistant.io"}
    ):
        return None
    filename = parts[-1]
    if host == "github.com":
        if len(parts) < 5 or parts[2] != "blob":
            return None
        return _yaml_path(parts[0], filename)
    if host == "raw.githubusercontent.com":
        if len(parts) < 4:
            return None
        return _yaml_path(parts[0], filename)
    if _HA_WEBSITE.fullmatch(host) and filename.endswith(".yaml"):
        return _yaml_path("homeassistant", filename)
    return _yaml_path(host, filename)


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

    def _local_extensions_file(self, url: str) -> Path | None:
        """Map a GitHub blueprint URL to a read-only local Extensions checkout when present."""
        match = _GITHUB_BLOB.fullmatch(url) or _GITHUB_RAW.fullmatch(url)
        if match is None:
            return None
        relative = match.group("path")
        if ".." in relative.split("/"):
            return None
        root = Path(self.hass.config.config_dir) / "sonoff-device-hub-extensions"
        candidate = root / relative
        try:
            if candidate.is_file() and candidate.resolve().is_relative_to(root.resolve()):
                return candidate
        except OSError:
            return None
        return None

    def _load_local_blueprint(self, path: Path, url: str) -> ImportedBlueprint:
        """Build an ImportedBlueprint from a local Extensions YAML file."""
        raw_yaml = path.read_text(encoding="utf-8")
        data = yaml_util.parse_yaml(raw_yaml)
        if not isinstance(data, dict):
            raise BlueprintHAError("verification_failed")
        blueprint = BlueprintModel(data, schema=BLUEPRINT_SCHEMA)
        # Match github importer: owner/stem from path …/automation/<owner>/<file>.yaml
        parts = path.parts
        owner = parts[-2] if len(parts) >= 2 else "local"
        suggested = f"{owner}/{path.stem}"
        return ImportedBlueprint(suggested, raw_yaml, blueprint)

    async def async_fetch(self, url: str, *, require_remote: bool = False) -> ImportedBlueprint:
        """Fetch and validate a blueprint URL the same way Settings → Import does."""
        try:
            imported = await fetch_blueprint_from_url(self.hass, url)
        except HomeAssistantError as error:
            local = None if require_remote else self._local_extensions_file(url)
            if local is None:
                raise BlueprintHAError("artifact_unavailable") from error
            try:
                imported = await self.hass.async_add_executor_job(
                    self._load_local_blueprint, local, url,
                )
            except (OSError, HomeAssistantError, ValueError, TypeError) as local_error:
                raise BlueprintHAError("artifact_unavailable") from local_error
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
        imported = await self.async_fetch(url, require_remote=True) if expected_path else await self.async_fetch(url)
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
