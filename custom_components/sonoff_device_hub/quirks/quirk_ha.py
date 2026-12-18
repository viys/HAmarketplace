"""Inspect native ZHA evidence on the pinned C3 baseline without device commands."""

import ast
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import os
import stat
from typing import NamedTuple

from homeassistant.components.zha.const import CONF_CUSTOM_QUIRKS_PATH, CONF_ENABLE_QUIRKS, DATA_ZHA
from homeassistant.components.zha.helpers import async_get_zha_device_proxy
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from zha.quirks import DEVICE_REGISTRY, QUIRK_REGISTRY_ENTRY_ATTR
from zigpy.const import SIG_ENDPOINTS, SIG_EP_INPUT, SIG_EP_OUTPUT, SIG_EP_PROFILE, SIG_EP_TYPE, SIG_MANUFACTURER, SIG_MODEL
from zigpy.device import ZigbeeDevice
from zigpy.zcl.clusters.general import Ota

from .quirk_file import is_hub_owned_quirk_filename
from .quirk_preflight import (
    MAX_QUIRK_BYTES, EndpointEvidence, QuirkPreflightError, QuirkTarget,
    configured_directory, custom_quirk_models,
)


@dataclass(frozen=True)
class QuirkObservation:
    """Keep HA's configured directory and installed source entirely local."""

    target: QuirkTarget
    directory: str
    selected_source: str | None
    active_source: str | None = None


def cached_target(device: ZigbeeDevice) -> QuirkTarget:
    """Use pre-quirk descriptors and cached firmware without sending a Zigbee read."""
    signature = device.original_signature
    if signature is None:
        if hasattr(device, QUIRK_REGISTRY_ENTRY_ATTR):
            raise QuirkPreflightError("compatibility_unknown")
        signature = device.get_signature()
    manufacturer = signature.get(SIG_MANUFACTURER)
    model = signature.get(SIG_MODEL)
    if not manufacturer or not model:
        raise QuirkPreflightError("compatibility_unknown")
    endpoints = []
    firmware = set()
    for endpoint_id, descriptor in sorted(signature.get(SIG_ENDPOINTS, {}).items()):
        profile_id, device_type = descriptor[SIG_EP_PROFILE], descriptor[SIG_EP_TYPE]
        if not isinstance(profile_id, int) or not isinstance(device_type, int):
            raise QuirkPreflightError("compatibility_unknown")
        endpoints.append(EndpointEvidence(
            endpoint_id, profile_id, device_type,
            frozenset(descriptor[SIG_EP_INPUT]), frozenset(descriptor[SIG_EP_OUTPUT]),
        ))
        # Only an OTA cluster present in the original signature can establish firmware.
        endpoint = device.endpoints.get(endpoint_id)
        ota = endpoint.out_clusters.get(Ota.cluster_id) if endpoint and Ota.cluster_id in descriptor[SIG_EP_OUTPUT] else None
        if ota is not None:
            # Cluster.get reads only the local cache, like the pinned native quirk matcher.
            cached = ota.get(Ota.AttributeDefs.current_file_version.id)
            if isinstance(cached, int) and not isinstance(cached, bool) and 0 <= cached <= 0xFFFFFFFF:
                firmware.add(int(cached))
    return QuirkTarget(manufacturer, model, frozenset(firmware), tuple(endpoints))


@callback
def observe_quirk(hass: HomeAssistant, device_id: str) -> QuirkObservation:
    """Bind compatibility checks to a physical paired device on the active gateway."""
    zha_data = hass.data.get(DATA_ZHA)
    if zha_data is None or zha_data.gateway_proxy is None:
        raise QuirkPreflightError("zha_not_ready")
    if not zha_data.yaml_config.get(CONF_ENABLE_QUIRKS, True):
        raise QuirkPreflightError("quirks_disabled")
    directory = zha_data.yaml_config.get(CONF_CUSTOM_QUIRKS_PATH)
    if not isinstance(directory, str):
        raise QuirkPreflightError("quirks_not_configured")
    device_entry = dr.async_get(hass).async_get(device_id)
    if (
        device_entry is None or device_entry.disabled_by is not None
        or device_entry.entry_type is dr.DeviceEntryType.SERVICE
        or zha_data.gateway_proxy.config_entry.entry_id not in device_entry.config_entries
        or not any(domain == "zha" for domain, _ in device_entry.identifiers)
        or not any(kind == dr.CONNECTION_ZIGBEE for kind, _ in device_entry.connections)
    ):
        raise QuirkPreflightError("incompatible_device")
    try:
        device = async_get_zha_device_proxy(hass, device_id).device.device
    except (AttributeError, KeyError, StopIteration, ValueError):
        raise QuirkPreflightError("compatibility_unknown") from None
    if not isinstance(device, ZigbeeDevice):
        raise QuirkPreflightError("incompatible_device")
    selected = DEVICE_REGISTRY.match_entry(device)
    # ZHA tags the resolved device with the entry actually applied to it.
    active = getattr(device, QUIRK_REGISTRY_ENTRY_ATTR, None)
    if any(entry is not None and (entry.source is None or not entry.source.file) for entry in (selected, active)):
        raise QuirkPreflightError("unidentified_quirk")
    return QuirkObservation(
        cached_target(device), directory, selected.source.file if selected else None, active.source.file if active else None,
    )


class QuirkBackup(NamedTuple):
    """Bind the approved local source, backup name and exact bytes."""

    source: str
    destination: str
    digest: str


def _read_script(path: Path) -> bytes | None:
    """Read a bounded regular file without following symlinks or opening a pipe."""
    if path.is_symlink():
        return None
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    try:
        with os.fdopen(os.open(path, flags), "rb") as stream:
            if stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raw = stream.read(MAX_QUIRK_BYTES + 1)
                if 0 < len(raw) <= MAX_QUIRK_BYTES:
                    return raw
    except OSError:
        pass
    return None


def plan_custom_quirk_backup(directory: Path, target: QuirkTarget, candidate: bytes) -> QuirkBackup | None:
    """Back up one same-model custom script; keep Hub installs independent of user filenames."""
    root = configured_directory(str(directory))
    identity = (target.manufacturer, target.model)
    dependencies = set()
    conflicts = []
    for parent, folders, names in os.walk(root, followlinks=False):
        folder = Path(parent)
        # ZHA walks Python packages and top-level modules without loading backup files.
        folders[:] = [name for name in folders if name.isidentifier() and (folder / name / "__init__.py").is_file()]
        for name in sorted(names):
            path = folder / name
            if path.suffix != ".py" or name.startswith("."):
                continue
            raw = _read_script(path)
            if raw is None:
                continue
            try:
                tree = ast.parse(raw)
            except (SyntaxError, UnicodeError, ValueError, RecursionError):
                continue
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.module:
                    dependencies.update(node.module.split("."))
                if isinstance(node, (ast.Import, ast.ImportFrom)):
                    dependencies.update(part for alias in node.names for part in alias.name.split("."))
            if is_hub_owned_quirk_filename(name):
                continue
            models = custom_quirk_models(tree)
            if models.intersection(target.registrations or {identity}):
                # A single backup cannot safely replace a multi-model registration.
                if len(target.registrations) > 1:
                    raise QuirkPreflightError("custom_quirk_conflict")
                # Backup only stores a root basename, so package layouts stay unresolved conflicts.
                if folder != root or name == "__init__.py":
                    raise QuirkPreflightError("custom_quirk_conflict")
                conflicts.append((path, sha256(raw).hexdigest()))
    if not conflicts:
        return None
    if len(conflicts) != 1:
        raise QuirkPreflightError("custom_quirk_conflict")
    path, digest = conflicts[0]
    # The Hub entry must cover the same target without narrowing by filters or firmware.
    reviewed = ast.parse(candidate)
    if path.stem in dependencies or custom_quirk_models(reviewed) != {identity} or any(
        isinstance(node, ast.Attribute) and ("filter" in node.attr or node.attr.startswith("firmware"))
        for node in ast.walk(reviewed)
    ):
        raise QuirkPreflightError("custom_quirk_conflict")
    destination = path.with_suffix(".back")
    if os.path.lexists(destination):
        destination = path.with_suffix(f".{digest[:12]}.back")
    if os.path.lexists(destination):
        raise QuirkPreflightError("custom_quirk_conflict")
    return QuirkBackup(path.name, destination.name, digest)


def move_quirk_backup(directory: Path, backup: QuirkBackup, *, restore: bool = False) -> None:
    """Move only the approved bytes and preserve any competing destination file."""
    root = configured_directory(str(directory))
    source, destination = root / backup.source, root / backup.destination
    if restore:
        source, destination = destination, source
        if not os.path.lexists(source):
            return
    raw = _read_script(source)
    if raw is None or sha256(raw).hexdigest() != backup.digest:
        raise QuirkPreflightError("target_changed")
    try:
        # A hard link reserves the destination atomically without replacing an existing backup.
        os.link(source, destination, follow_symlinks=False)
    except OSError:
        raise QuirkPreflightError("target_changed") from None
    linked = None
    try:
        linked = destination.lstat()
        if not os.path.samestat(source.lstat(), linked) or _read_script(destination) != raw:
            raise QuirkPreflightError("target_changed")
        source.unlink()
    except (OSError, QuirkPreflightError):
        # Clean up only the link this operation created when the original remains active.
        try:
            if linked is not None and os.path.samestat(destination.lstat(), linked) and _read_script(destination) == raw:
                destination.unlink()
        except OSError:
            pass
        raise QuirkPreflightError("target_changed") from None


def require_no_conflict(observation: QuirkObservation, package_root: Path, owned_file: Path | None = None) -> None:
    """Protect an already-matched built-in or custom quirk in paired-device operations."""
    for match in (observation.selected_source, observation.active_source):
        if match is None:
            continue
        source = Path(match).resolve()
        if owned_file is not None and source == Path(owned_file).resolve():
            continue
        if source.is_relative_to(Path(package_root).resolve()):
            raise QuirkPreflightError("built_in_quirk_conflict")
        raise QuirkPreflightError("custom_quirk_conflict")
