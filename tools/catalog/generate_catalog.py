"""Read Extensions authoring files and assemble the catalog document used by ZIP packaging."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sys
from tempfile import NamedTemporaryFile

import yaml

# Load the shared contract without importing Home Assistant.
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "custom_components/sonoff_device_hub/catalog"))
from catalog_sources import parse_card_header
from catalog_contract import IMAGE_PATH, MAX_IMAGE, validate_png

SCHEMA_VERSION = 1
REPO_ROOT = Path(__file__).resolve().parents[2] / "extensions"
BLUEPRINTS_ROOT = REPO_ROOT / "blueprints"
_BLUEPRINT_ID = re.compile(r"[a-z0-9]+(?:_[a-z0-9]+)*")
_DEVICE_ID = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_QUIRK_FIELDS = {"id", "repository", "commit", "file", "pr", "branch", "version"}
_DESCRIPTION_VERSION = re.compile(
    r"(?m)^[ \t]*version:[ \t]*['\"]?([0-9]+\.[0-9]+\.[0-9]+)['\"]?[ \t]*$",
)


class BlueprintLoader(yaml.SafeLoader):
    """Read Home Assistant blueprints without resolving their input placeholders."""


def blueprint_input(loader: yaml.SafeLoader, node: yaml.Node) -> str:
    """Leave Blueprint input values uninterpreted during metadata validation."""
    return loader.construct_scalar(node) if isinstance(node, yaml.ScalarNode) else ""


BlueprintLoader.add_constructor("!input", blueprint_input)


def check_blueprint_inputs(key: str, inputs: dict, devices: list[dict]) -> None:
    """Compare explicit selector evidence with the author's per-model bindings."""
    # Keep paths for diagnostics, including inputs nested in sections.
    pending = [("blueprint.input", inputs)]
    filters = []
    visited = set()
    while pending:
        prefix, group = pending.pop()
        if not isinstance(group, dict) or id(group) in visited:
            continue
        visited.add(id(group))
        for name, field in group.items():
            if not isinstance(field, dict):
                continue
            path = f"{prefix}.{name}"
            if "input" in field:
                pending.append((path, field["input"]))
            selector = field.get("selector") or {}
            if not isinstance(selector, dict) or "device" not in selector:
                continue
            device = selector["device"]
            value = device.get("filter") if isinstance(device, dict) else None
            for condition in (value if isinstance(value, list) else [value]):
                filters.append((path, condition if isinstance(condition, dict) else {}))

    for item in devices:
        declared = set(item["blueprints"].get(key, ()))
        evidence = {}
        uncertain = {}
        for path, condition in filters:
            platform = condition.get("integration")
            # A model-only input for another device cannot make this model's other platform ambiguous.
            if not platform:
                identities = {(field, condition[field]) for field in ("model", "model_id")
                              if isinstance(condition.get(field), str) and condition[field] and "{" not in condition[field]}
                if identities and not any(rule["predicates"].get(field) == value
                                          for rule in item["match_rules"] for field, value in identities):
                    continue
            for rule in item["match_rules"]:
                kind = rule["integration"]
                if isinstance(platform, str) and platform and "{" not in platform and platform != kind:
                    continue
                # A concrete mismatch excludes this rule even when another field is unknown.
                incomplete = platform != kind
                for field, expected in rule["predicates"].items():
                    if field == "manufacturer" and field not in condition:
                        continue
                    value = condition.get(field)
                    if not isinstance(value, str) or not value or "{" in value:
                        incomplete = True
                    elif value != expected:
                        break
                else:
                    if incomplete:
                        uncertain.setdefault(kind, set()).add(path)
                    else:
                        evidence[kind] = path
        label = f"{key}/{item['id']}"
        for kind in sorted(evidence.keys() - declared):
            print(f"WARNING: {label} {evidence[kind]} candidate {kind}", file=sys.stderr)
        if not declared:
            continue
        # One matching alternative suffices. An ambiguous input only affects its possible platforms.
        missing = declared - evidence.keys()
        excluded = missing - uncertain.keys()
        if evidence and excluded:
            raise ValueError(f"{label} {sorted(set(evidence.values()))} excludes {sorted(excluded)}")
        if missing:
            paths = {path for kind in missing for path in uncertain.get(kind, ())}
            locations = ", ".join(sorted(paths)) or "blueprint.input"
            print(f"WARNING: {label} {locations} uncertain integration", file=sys.stderr)


def blueprint_version(relative: str, devices: list[dict]) -> tuple[str, str]:
    """Read the version line in a Blueprint description and check its metadata."""
    path = BLUEPRINTS_ROOT / relative
    document = yaml.load(path.read_text(encoding="utf-8"), Loader=BlueprintLoader)
    if not isinstance(document, dict) or not isinstance(document.get("blueprint"), dict):
        raise ValueError(f"{path}: missing Blueprint metadata")
    description = document["blueprint"].get("description")
    matches = _DESCRIPTION_VERSION.findall(description) if isinstance(description, str) else []
    if len(matches) != 1:
        raise ValueError(f"{path}: expected one version: X.Y.Z line in blueprint.description")
    check_blueprint_inputs(path.stem, document["blueprint"].get("input", {}), devices)
    return path.stem, matches[0]


def blueprint_relative(blueprint_id: str) -> str:
    """Map a catalog blueprint id to the one curated automation file."""
    if not _BLUEPRINT_ID.fullmatch(blueprint_id):
        raise ValueError(f"invalid blueprint id: {blueprint_id}")
    relative = f"automation/sonoff/{blueprint_id}.yaml"
    if not (BLUEPRINTS_ROOT / relative).is_file():
        raise ValueError(f"missing blueprint: {relative}")
    return relative


class CatalogLoader(yaml.SafeLoader):
    """Read authoring YAML while rejecting duplicate keys."""

    def construct_mapping(self, node, deep=False):
        """Reject a key redefinition before YAML can overwrite its first value."""
        keys = set()
        for key_node, _ in node.value:
            key = self.construct_object(key_node, deep=deep)
            if not isinstance(key, str) or key in keys:
                raise ValueError(f"{node.start_mark}: invalid or duplicate key {key!r}")
            keys.add(key)
        return super().construct_mapping(node, deep=deep)


def load_yaml(path: Path) -> dict:
    """Read a named authoring document and require a mapping at the root."""
    with path.open(encoding="utf-8") as source:
        document = yaml.load(source, Loader=CatalogLoader)
    if not isinstance(document, dict):
        raise ValueError(f"{path}: expected a YAML mapping")
    return document


def _platforms(path: Path, label: str, platforms: object, allowed: set[str]) -> list[str]:
    """Normalize a nonempty platform list that stays inside the device platforms."""
    if (not isinstance(platforms, list) or not platforms
            or any(item not in ("zha", "mqtt") or item not in allowed for item in platforms)
            or len(set(platforms)) != len(platforms)):
        raise ValueError(f"{path}: {label} invalid platforms {platforms}")
    return [item for item in ("zha", "mqtt") if item in platforms]


def load_sources(root: Path) -> tuple[list[dict], dict, dict]:
    """Scan per-device YAML, embedded Quirks and official SONOFF card headers."""
    devices_dir = root / "devices"
    if not devices_dir.is_dir():
        raise ValueError(f"missing device sources: {devices_dir}")
    devices = []
    pins: dict[str, dict] = {}
    cards: dict[str, dict] = {}
    local_refs: set[str] = set()
    for path in sorted(devices_dir.glob("*.yaml")):
        device_id = path.stem
        if not _DEVICE_ID.fullmatch(device_id):
            raise ValueError(f"{path}: invalid device id")
        entry = load_yaml(path)
        devices.append(_expand_device(path, device_id, entry, pins, cards, local_refs))
    if not devices:
        raise ValueError(f"{devices_dir}: expected at least one device file")
    modules = root / "dashboard" / "sonoff"
    present = {item.stem for item in modules.glob("*.js")} if modules.is_dir() else set()
    extra = sorted(present - local_refs)
    missing = sorted(local_refs - present)
    if extra:
        raise ValueError(f"unreferenced local cards: {extra}")
    if missing:
        raise ValueError(f"missing local cards: {missing}")
    return devices, pins, cards


def load_devices(root: Path) -> list[dict]:
    """Return the expanded device records from one extensions source tree."""
    return load_sources(root)[0]


def _expand_device(
    path: Path, device_id: str, entry: dict, pins: dict, cards: dict, local_refs: set[str],
) -> dict:
    """Expand one device file and collect its Quirk pin and card declarations."""
    source = dict(entry)
    if source.keys() - {"model", "image", "integrations", "match_rules", "blueprints", "quirks", "dashboard"}:
        raise ValueError(f"{path}: unknown fields for {device_id}")
    if "image" in source:
        relative = f"devices/{source['image']}"
        if not IMAGE_PATH.fullmatch(relative):
            raise ValueError(f"{path}: invalid image for {device_id}")
        source["image"] = relative
    # Keep display models separate from the individual scalar match predicates.
    models = source.get("model")
    if isinstance(models, str):
        models = [models]
    if (not isinstance(models, list) or not models
            or any(not isinstance(m, str) or not m.strip() or m != m.strip() for m in models)
            or len(set(models)) != len(models)):
        raise ValueError(f"{path}: invalid or duplicate model for {device_id}")
    source["model"] = models
    integrations = source.pop("integrations", ["zha"])
    if not isinstance(integrations, list) or any(kind not in ("zha", "mqtt") for kind in integrations):
        raise ValueError(f"{path}: invalid integrations")
    if "match_rules" not in source:
        # Preserve IDs and predicates used by the existing catalog.
        source["match_rules"] = [
            {
                "id": f"{kind}-{device_id}" + (f"-{index + 1}" if index else ""), "integration": kind,
                "predicates": {"manufacturer": "SONOFF", ("model" if kind == "zha" else "model_id"): model},
            }
            for index, model in enumerate(models)
            for kind in integrations
        ]
    bindings = source.setdefault("blueprints", {})
    if not isinstance(bindings, dict):
        raise ValueError(f"{path}: {device_id} blueprints must be a mapping")
    allowed = {rule["integration"] for rule in source["match_rules"]}
    for key, platforms in bindings.items():
        bindings[key] = _platforms(path, f"{device_id}/{key}", platforms, allowed)
    source["quirks"] = _device_quirk(path, device_id, source.get("quirks"), pins)
    if "dashboard" in source:
        source["dashboard"] = _device_dashboard(path, device_id, source.get("dashboard"), allowed, cards, local_refs)
    return {"id": device_id, "manufacturer": "SONOFF", **source}


def _device_quirk(path: Path, device_id: str, declared: object, pins: dict) -> list[str]:
    """Read the optional embedded Quirk source and return the catalog ID list."""
    if declared is None:
        return []
    if not isinstance(declared, dict):
        raise ValueError(f"{path}: {device_id} quirks must be a mapping")
    if declared.keys() - _QUIRK_FIELDS:
        raise ValueError(f"{path}: unknown quirk fields for {device_id}")
    quirk_id = declared.get("id", f"{device_id}-quirk")
    if not isinstance(quirk_id, str) or not _DEVICE_ID.fullmatch(quirk_id):
        raise ValueError(f"{path}: invalid quirk id for {device_id}")
    source = {key: value for key, value in declared.items() if key != "id"}
    previous = pins.get(quirk_id)
    if previous is not None and previous != source:
        raise ValueError(f"{path}: conflicting quirk source for {quirk_id}")
    pins[quirk_id] = source
    return [quirk_id]


def _device_dashboard(
    path: Path, device_id: str, declared: object, allowed: set[str], cards: dict, local_refs: set[str],
) -> list[str]:
    """Collect official SONOFF card platform lists from one device."""
    if declared is None:
        return []
    if not isinstance(declared, dict):
        raise ValueError(f"{path}: {device_id} dashboard must be a mapping")
    ids = []
    for card_id, value in declared.items():
        if not isinstance(card_id, str) or not _DEVICE_ID.fullmatch(card_id):
            raise ValueError(f"{path}: invalid card id {card_id}")
        if not isinstance(value, list):
            raise ValueError(f"{path}: {device_id}/{card_id} must declare platforms")
        platforms = _platforms(path, f"{device_id}/{card_id}", value, allowed)
        _merge_local_card(path, card_id, platforms, cards, local_refs)
        ids.append(card_id)
    return ids


def _merge_local_card(path: Path, card_id: str, platforms: list[str], cards: dict, local_refs: set[str]) -> None:
    """Read one local card header and reject a platform conflict across devices."""
    module = path.parents[1] / "dashboard" / "sonoff" / f"{card_id}.js"
    header = parse_card_header(module) if module.is_file() else None
    if header is None:
        raise ValueError(f"{path}: missing local card {card_id}")
    source = {**header, "integrations": platforms, "asset": f"{card_id}.js"}
    previous = cards.get(card_id)
    if previous is not None:
        if previous["integrations"] != platforms:
            raise ValueError(f"{path}: conflicting platforms for {card_id}")
        if {key: previous.get(key) for key in ("title", "version", "description")} != {
            key: header.get(key) for key in ("title", "version", "description")
        }:
            raise ValueError(f"{path}: conflicting local card {card_id}")
    cards[card_id] = source
    local_refs.add(card_id)


def device_images(devices: list[dict]) -> dict[str, bytes]:
    """Read only declared artwork once for the extensions ZIP."""
    files = {}
    for relative in sorted({d["image"] for d in devices if "image" in d}):
        path = REPO_ROOT / relative
        if path.resolve() != REPO_ROOT.resolve() / relative:
            raise ValueError(f"invalid image path: {relative}")
        with path.open("rb") as stream:
            raw = stream.read(MAX_IMAGE + 1)
        validate_png(raw)
        files[relative] = raw
    return files


def build_catalog(
    quirks: dict, cards: dict, devices: list[dict] | None = None,
) -> dict:
    """Assemble device records, Blueprint versions and resolved extension records."""
    if devices is None:
        devices, loaded_quirks, loaded_cards = load_sources(REPO_ROOT)
        quirks = quirks or loaded_quirks
        cards = cards or loaded_cards
    blueprints = {}
    referenced = set()
    ids = {blueprint_id for device in devices for blueprint_id in device["blueprints"]}
    for blueprint_id in sorted(ids):
        relative = blueprint_relative(blueprint_id)
        stem, version = blueprint_version(relative, devices)
        if stem != blueprint_id or stem in blueprints:
            raise ValueError(f"duplicate blueprint ID: {stem}")
        blueprints[stem] = {"path": relative, "version": version}
        referenced.add(relative)
    unlisted = {path.relative_to(BLUEPRINTS_ROOT).as_posix() for path in BLUEPRINTS_ROOT.rglob("*.yaml")} - referenced
    if unlisted:
        raise ValueError(f"unreferenced blueprints: {sorted(unlisted)}")

    return {
        "devices": devices, "blueprints": blueprints, "quirks": quirks, "dashboard": cards,
    }


def write_catalog(path: Path, document: dict, *, indent: int | None = None) -> None:
    """Atomically replace a local catalog so HA never reads a partial rebuild."""
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(document, sort_keys=True, ensure_ascii=False, indent=indent) + "\n"
    with NamedTemporaryFile(mode="wb", dir=path.parent, delete=False) as temporary:
        temp_path = Path(temporary.name)
        temporary.write(data.encode("utf-8"))
    try:
        temp_path.replace(path)
    finally:
        temp_path.unlink(missing_ok=True)


def utc_second() -> str:
    """Use one portable UTC second for a catalog and its archive."""
    # Keep filenames and wire timestamps independent of the host timezone.
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def main() -> int:
    """Refuse the retired URL catalog command."""
    print(
        "ERROR: Hub catalogs are packaged as extensions ZIPs. "
        "Run python -m tools.package.package_extensions",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
