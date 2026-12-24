"""Build a complete catalog from the Extensions authoring files."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import sys
from tempfile import NamedTemporaryFile
from urllib.error import HTTPError
from urllib.parse import quote, urlsplit

import yaml
from jsonschema import ValidationError

from catalog_sources import (
    unique_json_object, validate_catalog, REPOSITORY, download, pages_relative, quirk_artifact,
    check_quirk_overlaps, resolve_card, resolve_quirk,
)
from merge_pages import preserve_prefix
from catalog_contract import IMAGE_PATH, MAX_IMAGE, validate_png
from publication import KINDS, production_devices, publication_plan

SCHEMA_VERSION = 1
REPO_ROOT = Path(__file__).resolve().parents[2] / "extensions"
BLUEPRINTS_ROOT = REPO_ROOT / "blueprints"
_BLUEPRINT_ID = re.compile(r"[a-z0-9]+(?:_[a-z0-9]+)*")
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


def load_devices(path: Path) -> list[dict]:
    """Expand each device in the shared manifest into the Hub's matching model."""
    devices = []
    for device_id, entry in sorted(load_yaml(path).items()):
        if not isinstance(entry, dict):
            raise ValueError(f"{path}: device {device_id} must be a mapping")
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
            if (not isinstance(platforms, list) or not platforms
                    or any(p not in ("zha", "mqtt") or p not in allowed for p in platforms)
                    or len(set(platforms)) != len(platforms)):
                raise ValueError(f"{path}: {device_id}/{key} invalid platforms {platforms}")
            bindings[key] = [p for p in ("zha", "mqtt") if p in platforms]
        devices.append({"id": device_id, "manufacturer": "SONOFF", "quirks": [], **source})
    return devices


def device_images(devices: list[dict]) -> dict[str, bytes]:
    """Read only declared artwork once for both Pages and offline packages."""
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
        devices = load_devices(REPO_ROOT / "devices" / "catalog.yaml")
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


def read_baseline(path: Path | None, url: str | None, initialize: bool) -> tuple[dict, bool]:
    """Load the last catalog. Only its schema_version gates replacement."""
    if path is None and url is None:
        return {}, False
    try:
        raw = path.read_bytes() if path is not None else download(url)
    except HTTPError as error:
        if initialize and error.code == 404:
            error.close()
            return {}, False
        raise
    baseline = json.loads(raw, object_pairs_hook=unique_json_object)
    found = baseline.get("schema_version") if isinstance(baseline, dict) else None
    if type(found) is int and found > SCHEMA_VERSION:
        raise ValueError(f"refusing to replace catalog schema {found} with schema {SCHEMA_VERSION}")
    # Drop the retired snapshot counter so a schema 1 file can still be a baseline.
    # Do not revalidate ids or URLs: a schema 1 file may predate today's quirk id grammar.
    legacy_revision = isinstance(baseline, dict) and baseline.pop("revision", None) is not None
    return baseline, legacy_revision


def migrate_blueprint_bindings(previous: dict, live: dict) -> dict:
    """Convert the original Pages baseline without changing its rollback snapshot."""
    devices = previous["devices"]
    # Normalize only the production baseline. Preserve the original bytes for rollback.
    if any(isinstance(item["model"], str) for item in devices):
        devices = [dict(item, model=[item["model"]]) if isinstance(item["model"], str) else item
                   for item in devices]
        previous = {**previous, "devices": devices}
    if not any(isinstance(item["blueprints"], list) for item in devices):
        return previous
    # Never infer legacy platforms from match rules or from unpublished logic.
    sources = {item["id"]: item for item in load_devices(REPO_ROOT / "devices/catalog.yaml")}
    migrated = []
    for device in devices:
        ids = device["blueprints"]
        source = sources.get(device["id"])
        if not isinstance(ids, list) or len(ids) != len(set(ids)):
            raise ValueError("invalid legacy blueprint references")
        if ids and source:
            # A stable ID alone does not prove that the same physical devices will match.
            for field in ("manufacturer", "model", "match_rules"):
                if source[field] != device.get(field):
                    raise ValueError(f"legacy device {device['id']} conflicting {field}: "
                                     f"published={device.get(field)!r}, source={source[field]!r}")
        bindings = {}
        for key in ids:
            if not source or key not in source["blueprints"] or key not in previous["blueprints"]:
                raise ValueError(f"unverified legacy binding {device['id']}/{key}")
            path = "blueprints/" + blueprint_relative(key)
            if (REPO_ROOT / path).read_bytes().replace(b"\r\n", b"\n") != live.get(path):
                raise ValueError(f"unverified legacy blueprint file {key}")
            bindings[key] = source["blueprints"][key]
        migrated.append({**device, "blueprints": bindings})
    return {**previous, "devices": migrated}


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


def published_files_missing(catalog: dict, pages_base: str) -> bool:
    """Report a catalog whose fixed Pages files are absent or unreadable."""
    fields = (("blueprints", "import_url"), ("quirks", "download_url"), ("dashboard", "download_url"))
    for section, field in fields:
        entries = catalog.get(section) or {}
        if not isinstance(entries, dict):
            return True
        for entry in entries.values():
            url = entry.get(field) if isinstance(entry, dict) else None
            if pages_relative(pages_base, url) is None:
                continue
            try:
                download(url)
            except HTTPError as error:
                # The missing-file check consumes the response without reading its body.
                error.close()
                return True
            except (OSError, ValueError):
                return True
    return False


def current_digests(catalog: dict, blobs: dict, base: str) -> dict:
    """Hash the selected Pages bytes, including retained versions."""
    digests = {kind: {} for kind in KINDS}
    for kind in KINDS:
        for key, entry in catalog[kind].items():
            url = entry["import_url" if kind == "blueprints" else "download_url"]
            path = pages_relative(base, url)
            # Third-party cards are identified by their external asset URL.
            if kind == "dashboard" and url is None and entry["version"] is None:
                # The original generator hashed the empty URL for unavailable cards.
                raw = b""
            elif path is None and kind == "dashboard" and url and url.startswith("https://github.com/"):
                raw = url.encode()
            elif path and blobs.get(path):
                raw = blobs[path]
            else:
                raise ValueError(f"missing production resource: {kind}/{key}")
            digests[kind][key] = {"version": entry["version"] or "", "sha256": sha256(raw).hexdigest()}
    return digests


def reject_version_reuse(previous: dict, current: dict) -> None:
    """Forbid a second production publish of the same version with different bytes."""
    if not previous:
        return
    for section in ("blueprints", "quirks", "dashboard"):
        old_section = previous.get(section) or {}
        new_section = current.get(section) or {}
        if not isinstance(old_section, dict) or not isinstance(new_section, dict):
            raise ValueError("resource digests must map ids to versioned hashes")
        for key, item in new_section.items():
            old = old_section.get(key)
            if not isinstance(item, dict) or not isinstance(old, dict):
                continue
            if (
                old.get("version")
                and old.get("version") == item.get("version")
                and old.get("sha256") != item.get("sha256")
            ):
                raise ValueError(
                    f"{section} {key} version {item.get('version')} already published with different content"
                )


def stage_quirks(directory: Path, url: str, previous: dict, current: dict, blobs: dict) -> None:
    """Stage the accepted files. Pages takes the rollback snapshot under its deployment lock."""
    if previous:
        write_catalog(directory / "catalog.previous.json", previous)
    for relative, raw in blobs.items():
        target = directory / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(raw)
    shutil.copyfile(REPO_ROOT.parent / "LICENSE", directory / "LICENSE")


def verify_remote_file(url: str, path: Path) -> None:
    """Require the published Git file to match the checked-out authoring input."""
    try:
        remote = download(url)
    except OSError as error:
        raise ValueError(f"could not read published file {path}: {error}") from error
    # Git for Windows can check out the same text file with CRLF line endings.
    local = path.read_bytes()
    if path.suffix != ".png":
        remote, local = remote.replace(b"\r\n", b"\n"), local.replace(b"\r\n", b"\n")
    if remote != local:
        raise ValueError(f"published file differs from the working copy: {path}")


def preview_quirk(source: dict) -> dict:
    """Copy the declared pin into a download URL without contacting GitHub."""
    repo, commit, file = (source[name] for name in ("repository", "commit", "file"))
    return {
        "version": source["version"],
        "download_url": f"https://raw.githubusercontent.com/{repo}/{commit}/{file}",
    }


def build_from_sources(
    previous: dict, *, repository: str | None = None, ref: str = "master",
    link_ref: str | None = None, pages: str | None = None, publish: bool = False,
    host_on_pages: bool = False, live: dict | None = None,
) -> tuple[dict, dict]:
    """Assemble a catalog, optionally selecting production changes against a verified tree."""
    devices = load_devices(REPO_ROOT / "devices" / "catalog.yaml")
    listed = load_cards(REPO_ROOT / "dashboard" / "catalog.yaml")
    pins = load_yaml(REPO_ROOT / "quirks" / "catalog.yaml")
    base = build_catalog(pins, listed, devices)
    if live is not None:
        # A missing source tree must never be interpreted as mass retirement.
        if not BLUEPRINTS_ROOT.is_dir():
            raise ValueError("missing blueprint source tree")
        for kind in KINDS:
            refs = {item for device in devices for item in device.get(kind, [])}
            if refs != base[kind].keys():
                raise ValueError(f"unmatched {kind} source references")
    cards = {
        key: resolve_card(key, source, previous.get("dashboard", {}).get(key, {}), REPO_ROOT)
        if publish or "repository" not in source else source
        for key, source in listed.items()
    }
    quirks, blobs, dashboard = {}, {}, {}
    if live is not None:
        plan = publication_plan(previous, {**base, "dashboard": cards})
        verified = set()
        for key, action in plan["blueprints"].items():
            if action != "keep":
                continue
            relative = "blueprints/" + base["blueprints"][key]["path"]
            if (REPO_ROOT / relative).read_bytes().replace(b"\r\n", b"\n") == live.get(relative):
                verified.add(key)
            else:
                print(f"WARNING: {key} differs from production, retaining platform bindings", file=sys.stderr)
        base["devices"] = production_devices(previous.get("devices", []), devices, plan, verified)
        # Remove retained items from the work lists before fetching any new pins.
        for kind, pending, target in (("blueprints", base["blueprints"], base["blueprints"]),
                                      ("quirks", pins, quirks), ("dashboard", cards, dashboard)):
            for key, action in plan[kind].items():
                if action in ("add", "upgrade", "remove"):
                    continue
                pending.pop(key)
                entry = previous[kind][key]
                if action == "disable":
                    # Keep device references but remove access to the blocked release.
                    entry = {**entry, "version": None, "download_url": None}
                target[key] = entry
                path = pages_relative(pages, entry.get("import_url") or entry.get("download_url"))
                if path:
                    blobs[path] = live[path]
    for key, source in pins.items():
        if publish:
            models = {
                (rule["predicates"]["manufacturer"], rule["predicates"]["model"])
                for device in devices if key in device.get("quirks", [])
                for rule in device["match_rules"] if rule["integration"] == "zha"
            }
            entry, raw = resolve_quirk(key, source, models, include_url=repository is not None)
            quirks[key] = entry
            blobs[quirk_artifact(key, entry)] = raw
        else:
            quirks[key] = preview_quirk(source)
    if publish:
        check_quirk_overlaps(quirks, blobs)
    if repository is None:
        raise ValueError("--repository is required")

    if host_on_pages and not pages:
        raise ValueError("hosting files on Pages requires a Pages URL")
    # Authoring files are stored under extensions/ in this repository.
    # Preview links follow one branch. Production copies the files to fixed Pages
    # paths, because Home Assistant updates a blueprint by fetching the stored source URL.
    source_root = "extensions"
    pinned = quote(ref, safe="/")
    link = quote(link_ref or ref, safe="/")
    raw_root = f"https://raw.githubusercontent.com/{repository}/{pinned}/{source_root}"
    link_raw = f"https://raw.githubusercontent.com/{repository}/{link}/{source_root}"
    link_blob = f"https://github.com/{repository}/blob/{link}/{source_root}"
    for relative, raw in device_images(base["devices"]).items():
        if publish:
            verify_remote_file(f"{raw_root}/{relative}", REPO_ROOT / relative)
        if host_on_pages:
            # Clients keep each URL indefinitely. Replacing artwork requires a new filename.
            if live and relative in live and live[relative] != raw:
                raise ValueError(f"rename changed device image: {relative}")
            blobs[relative] = raw
    for device in base["devices"]:
        if "image" in device:
            device["image"] = f"{pages if host_on_pages else link_raw}/{device['image']}"
    for key, entry in base["blueprints"].items():
        if "import_url" in entry:
            continue
        relative = f"blueprints/{entry.pop('path')}"
        local = REPO_ROOT / relative
        if publish:
            verify_remote_file(f"{raw_root}/{relative}", local)
        if host_on_pages:
            blobs[relative] = local.read_bytes().replace(b"\r\n", b"\n")
            entry["import_url"] = f"{pages}/{relative}"
        else:
            entry["import_url"] = f"{link_blob}/{relative}"
    for key, entry in quirks.items():
        if host_on_pages and key in pins:
            relative = quirk_artifact(key, entry)
            if relative not in blobs:
                raise ValueError(f"missing quirk bytes: {key}")
            entry["download_url"] = f"{pages}/{relative}"

    for key, card in cards.items():
        if "repository" in card:
            release = card.get("release")
            url = release["url"] if release else None
            version = (card.get("version") or release["tag"]) if release else None
        else:
            relative = f"dashboard/sonoff/{card['asset']}"
            local = REPO_ROOT / relative
            if publish:
                verify_remote_file(f"{raw_root}/{relative}", local)
            if host_on_pages:
                blobs[relative] = local.read_bytes().replace(b"\r\n", b"\n")
                url = f"{pages}/{relative}"
            else:
                url = f"{link_raw}/{relative}"
            version = card["version"]
        dashboard[key] = {"title": card["title"], "integrations": card["integrations"],
                          "version": version, "download_url": url}
    for device in devices:
        for blueprint_id in device["blueprints"]:
            if blueprint_id not in base["blueprints"]:
                raise ValueError(f"unknown blueprint id: {blueprint_id}")
        for quirk_id in device["quirks"]:
            if quirk_id not in quirks:
                raise ValueError(f"unknown quirk id: {quirk_id}")
        for card_id in device.get("dashboard") or []:
            if card_id not in dashboard:
                raise ValueError(f"unknown card id: {card_id}")
    document = {**base, "schema_version": SCHEMA_VERSION, "dashboard": dashboard, "quirks": quirks}
    validate_catalog(document)
    return document, blobs


def load_cards(manifest: Path) -> dict:
    """Merge card authoring groups while preserving the kind and unique IDs."""
    groups = load_yaml(manifest)
    if set(groups) != {"upstream", "sonoff"}:
        raise ValueError(f"{manifest}: expected upstream and sonoff groups")
    cards = {}
    for kind, group in groups.items():
        if not isinstance(group, dict):
            raise ValueError(f"{manifest}: expected a mapping for {kind}")
        for key, source in group.items():
            if key in cards or not isinstance(source, dict) or ("repository" in source) != (kind == "upstream"):
                raise ValueError(f"{manifest}: duplicate card or incorrect source kind: {key}")
            cards[key] = source
    return cards


def utc_second() -> str:
    """Use one portable UTC second for a catalog and its optional archive."""
    # Keep filenames and wire timestamps independent of the host timezone.
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def catalog_content(document: dict) -> dict:
    """Compare publication payloads without the clock or mutating backups."""
    # Nested fields remain part of the comparison.
    return {key: value for key, value in document.items() if key != "built_at"}


def main() -> int:
    """Generate a fork preview or a production Pages artifact from the same sources."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--repository", help="GitHub Extensions repository (owner/repo)")
    parser.add_argument("--ref", default="master",
                        help="Commit or branch used to verify first-party files")
    parser.add_argument("--link-ref",
                        help="Stable Git ref for preview blueprint and dashboard links. Defaults to --ref")
    parser.add_argument("--host-on-pages", action="store_true",
                        help="Copy blueprint, quirk, and first-party dashboard files to fixed Pages paths")
    baseline_source = parser.add_mutually_exclusive_group()
    baseline_source.add_argument("--previous", type=Path, help="Last valid catalog for Release fallback")
    baseline_source.add_argument("--published-url", help="Official catalog URL and Pages build baseline")
    parser.add_argument("--initialize", action="store_true", help="Initialize only if the official URL returns 404")
    parser.add_argument("--rollback", action="store_true", help="Republish the previous Catalog snapshot")
    parser.add_argument("--acceptance", action="store_true",
                        help="Write changed.txt beside the catalog for a later publish")
    parser.add_argument("--enforce-version-lock", action="store_true",
                        help="Select production updates by version and verify both input and output digests")
    args = parser.parse_args()
    if args.repository and not REPOSITORY.fullmatch(args.repository):
        parser.error("--repository must use owner/repo")
    for name, value in (("--ref", args.ref), ("--link-ref", args.link_ref)):
        if value and (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,127}", value) or any(
            part in {"", ".", ".."} for part in value.split("/")
        )):
            parser.error(f"{name} must be a valid Git ref")
    url = args.published_url
    if url and (
        urlsplit(url).scheme != "https" or not url.endswith("/catalog.json")
        or args.output.name != "catalog.json"
    ):
        parser.error("a Pages build requires an HTTPS /catalog.json URL and a catalog.json output")
    if args.initialize and not url:
        parser.error("--initialize requires --published-url")
    if args.rollback and (not url or args.initialize):
        parser.error("--rollback requires --published-url and an existing publication")
    if args.enforce_version_lock and (not args.host_on_pages or args.rollback):
        parser.error("--enforce-version-lock requires a hosted production build")
    if args.host_on_pages and not url:
        parser.error("--host-on-pages requires --published-url")
    if not args.repository and not args.rollback:
        parser.error("--repository is required")

    try:
        live = None
        previous_digest = {}
        pages_base = url.removesuffix("/catalog.json") if url else ""
        if args.enforce_version_lock:
            live = preserve_prefix(url)
            if live is None and not args.initialize:
                raise ValueError("production baseline missing, explicit initialization required")
            live = live or {}
            previous = json.loads(live.get("catalog.json", b"{}"), object_pairs_hook=unique_json_object)
            legacy_revision = False
            if live:
                original = previous
                previous = migrate_blueprint_bindings(original, live)
                legacy_revision = previous is not original
                validate_catalog(previous)
                previous_digest = json.loads(live["resource-digests.json"], object_pairs_hook=unique_json_object)
                if previous_digest != current_digests(previous, live, pages_base):
                    raise ValueError("production baseline digest mismatch")
        else:
            previous, legacy_revision = read_baseline(args.previous, url, args.initialize)
        if previous and previous.get("schema_version") != SCHEMA_VERSION:
            raise ValueError("the current Catalog baseline must be schema 1")
        if args.rollback:
            restored, _legacy = read_baseline(None, url.replace("/catalog.json", "/catalog.previous.json"), False)
            if (restored.get("schema_version") != previous.get("schema_version")
                    or catalog_content(restored) == catalog_content(previous)):
                raise ValueError("rollback snapshot must differ from the current snapshot")
            catalog, blobs = restored, {}
        else:
            catalog, blobs = build_from_sources(
                previous, repository=args.repository, ref=args.ref,
                link_ref=args.link_ref,
                pages=url.removesuffix("/catalog.json") if url else None,
                publish=url is not None,
                host_on_pages=args.host_on_pages, live=live,
            )
        digests = None
        if live is not None:
            digests = current_digests(catalog, blobs, pages_base)
            reject_version_reuse(previous_digest, digests)
        if live and legacy_revision:
            # Pages compares the unmodified live JSON under the deployment lock.
            previous = original
        content_changed = catalog_content(catalog) != catalog_content(previous)
        if not args.rollback:
            if not url or content_changed:
                catalog["built_at"] = utc_second()
            elif "built_at" in previous:
                catalog["built_at"] = previous["built_at"]
        changed = content_changed or legacy_revision
        # Identical JSON still needs a republish when a fixed Pages file is gone.
        if live is None and url and not changed and published_files_missing(catalog, pages_base):
            changed = True
        # Record whether preview existed so a later 404 cannot silently discard its backup.
        if url and changed and previous and args.acceptance and not args.host_on_pages and not args.rollback:
            write_catalog(args.output.parent / "catalog.previous.json", previous)
        if url and changed and (args.host_on_pages or args.rollback):
            if previous:
                validate_catalog(catalog)
            stage_quirks(args.output.parent, pages_base, previous, catalog, blobs)
            if digests is not None:
                write_catalog(args.output.parent / "resource-digests.json", digests)
        write_catalog(args.output, catalog)
        if args.acceptance:
            (args.output.parent / "changed.txt").write_text(f"{str(changed).lower()}\n", encoding="ascii")
        if url and (github_output := os.environ.get("GITHUB_OUTPUT")):
            with open(github_output, "a", encoding="utf-8") as stream:
                stream.write(f"changed={str(changed).lower()}\n")
    except (ValueError, ValidationError, OSError, KeyError, TypeError, SyntaxError, yaml.YAMLError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print(f"Generated catalog with {len(catalog['devices'])} devices")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
