"""Build a complete catalog from the Extensions authoring files."""

from __future__ import annotations

import argparse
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
    resolve_card, resolve_quirk,
)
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


def blueprint_version(relative: str) -> tuple[str, str]:
    """Read the version line in a Blueprint description and check its metadata."""
    path = BLUEPRINTS_ROOT / relative
    document = yaml.load(path.read_text(encoding="utf-8"), Loader=BlueprintLoader)
    if not isinstance(document, dict) or not isinstance(document.get("blueprint"), dict):
        raise ValueError(f"{path}: missing Blueprint metadata")
    description = document["blueprint"].get("description")
    matches = _DESCRIPTION_VERSION.findall(description) if isinstance(description, str) else []
    if len(matches) != 1:
        raise ValueError(f"{path}: expected one version: X.Y.Z line in blueprint.description")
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
        if source.keys() - {"model", "integrations", "match_rules", "blueprints", "quirks", "dashboard"}:
            raise ValueError(f"{path}: unknown fields for {device_id}")
        integrations = source.pop("integrations", ["zha"])
        if not isinstance(integrations, list) or any(kind not in ("zha", "mqtt") for kind in integrations):
            raise ValueError(f"{path}: invalid integrations")
        if "match_rules" not in source:
            # Preserve IDs and predicates used by the existing catalog.
            source["match_rules"] = [
                {
                    "id": f"{kind}-{device_id}", "integration": kind,
                    "predicates": {"manufacturer": "SONOFF", ("model" if kind == "zha" else "model_id"): source["model"]},
                }
                for kind in integrations
            ]
        devices.append({"id": device_id, "manufacturer": "SONOFF", "blueprints": [], "quirks": [], **source})
    return devices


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
        stem, version = blueprint_version(relative)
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


def write_catalog(path: Path, document: dict) -> None:
    """Atomically replace a local catalog so HA never reads a partial rebuild."""
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(document, sort_keys=True, ensure_ascii=False) + "\n"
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
            except (OSError, ValueError):
                return True
    return False


def current_digests(catalog: dict, blobs: dict) -> dict:
    """Hash the bytes published for each versioned extension resource."""
    digests = {"blueprints": {}, "quirks": {}, "dashboard": {}}
    for key, entry in catalog.get("blueprints", {}).items():
        if not isinstance(entry, dict):
            raise ValueError(f"invalid blueprint entry: {key}")
        raw = (BLUEPRINTS_ROOT / blueprint_relative(key)).read_bytes().replace(b"\r\n", b"\n")
        digests["blueprints"][key] = {"version": entry.get("version") or "", "sha256": sha256(raw).hexdigest()}
    for key, entry in catalog.get("quirks", {}).items():
        if not isinstance(entry, dict):
            raise ValueError(f"invalid quirk entry: {key}")
        raw = blobs.get(quirk_artifact(key, entry))
        if not isinstance(raw, (bytes, bytearray)):
            raise ValueError(f"missing quirk bytes: {key}")
        digests["quirks"][key] = {"version": entry.get("version") or "", "sha256": sha256(raw).hexdigest()}
    for key, entry in catalog.get("dashboard", {}).items():
        if not isinstance(entry, dict):
            raise ValueError(f"invalid dashboard entry: {key}")
        url = entry.get("download_url") or ""
        marker = "/dashboard/sonoff/"
        if marker in url:
            path = REPO_ROOT / "dashboard" / "sonoff" / url.rsplit("/", 1)[-1]
            if not path.is_file():
                raise ValueError(f"missing dashboard file: {path.name}")
            raw = path.read_bytes().replace(b"\r\n", b"\n")
            digest = sha256(raw).hexdigest()
        else:
            # Third-party identity is the release asset URL, not a local file.
            digest = sha256(url.encode()).hexdigest()
        digests["dashboard"][key] = {"version": entry.get("version") or "", "sha256": digest}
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


def load_resource_digests(catalog_url: str) -> dict:
    """Read the production digest file. A 404 means this site has no lock yet."""
    url = catalog_url.removesuffix("/catalog.json") + "/resource-digests.json"
    try:
        raw = download(url)
    except HTTPError as error:
        error.close()
        if error.code == 404:
            return {}
        raise ValueError(f"could not read published resource digests: {error}") from error
    document = json.loads(raw)
    if not isinstance(document, dict):
        raise ValueError("published resource digests must be an object")
    return document


def reject_same_version_bytes(pages_base: str, previous: dict, current: dict, blobs: dict) -> None:
    """Refuse a production publish that keeps a version but changes the file Pages already serves."""
    if not previous:
        return
    fields = {"blueprints": "import_url", "quirks": "download_url", "dashboard": "download_url"}
    for section, field in fields.items():
        old_section = previous.get(section) or {}
        new_section = current.get(section) or {}
        if not isinstance(old_section, dict) or not isinstance(new_section, dict):
            raise ValueError(f"catalog {section} must be an object")
        for key, item in new_section.items():
            old = old_section.get(key)
            if not isinstance(item, dict) or not isinstance(old, dict):
                continue
            if not old.get("version") or old.get("version") != item.get("version"):
                continue
            relative = pages_relative(pages_base, item.get(field))
            if relative is None or relative not in blobs:
                continue
            url = f"{pages_base.rstrip('/')}/{relative}"
            try:
                live = download(url)
            except HTTPError as error:
                error.close()
                if error.code == 404:
                    continue
                raise ValueError(f"could not verify published file {url}") from error
            except OSError as error:
                raise ValueError(f"could not verify published file {url}") from error
            if live.replace(b"\r\n", b"\n") != blobs[relative].replace(b"\r\n", b"\n"):
                raise ValueError(
                    f"{section} {key} version {item.get('version')} already published with different content"
                )


def stage_quirks(directory: Path, url: str, previous: dict, current: dict, blobs: dict) -> None:
    """Stage the fixed Pages files and keep the bytes they replace for rollback."""
    if previous:
        write_catalog(directory / "catalog.previous.json", previous)
        for relative in blobs:
            live_url = f"{url}/{relative}"
            try:
                old = download(live_url)
            except HTTPError as error:
                error.close()
                if error.code == 404:
                    continue
                raise ValueError(f"could not read {live_url}") from error
            except OSError as error:
                raise ValueError(f"could not read {live_url}") from error
            target = directory / "previous-hosted" / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(old)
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
    if remote.replace(b"\r\n", b"\n") != path.read_bytes().replace(b"\r\n", b"\n"):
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
    host_on_pages: bool = False,
) -> tuple[dict, dict]:
    """Assemble a local catalog, or resolve and check sources for a Pages build."""
    devices = load_devices(REPO_ROOT / "devices" / "catalog.yaml")
    quirks, blobs = {}, {}
    listed = load_cards(REPO_ROOT / "dashboard" / "catalog.yaml")
    if publish:
        for key, source in load_yaml(REPO_ROOT / "quirks" / "catalog.yaml").items():
            models = {
                (rule["predicates"]["manufacturer"], rule["predicates"]["model"])
                for device in devices if key in device.get("quirks", [])
                for rule in device["match_rules"] if rule["integration"] == "zha"
            }
            entry, raw = resolve_quirk(key, source, models, include_url=repository is not None)
            quirks[key] = entry
            blobs[quirk_artifact(key, entry)] = raw
        old_cards = previous.get("dashboard", {})
        cards = {
            key: resolve_card(key, source, old_cards.get(key, {}), REPO_ROOT)
            for key, source in listed.items()
        }
    else:
        quirks = {
            key: preview_quirk(source)
            for key, source in load_yaml(REPO_ROOT / "quirks" / "catalog.yaml").items()
        }
        cards = {
            key: source if "repository" in source else resolve_card(key, source, {}, REPO_ROOT)
            for key, source in listed.items()
        }
    # Reuse Blueprint parsing and source-reference checks from the existing compiler.
    base = build_catalog({
        key: {field: value for field, value in entry.items() if field != "download_url"}
        for key, entry in quirks.items()
    }, cards, devices)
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
    for key, entry in base["blueprints"].items():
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
        if host_on_pages:
            relative = quirk_artifact(key, entry)
            if relative not in blobs:
                raise ValueError(f"missing quirk bytes: {key}")
            entry["download_url"] = f"{pages}/{relative}"

    dashboard = {}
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
            if card_id not in cards:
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
                        help="Reject a production publish that reuses a version with different bytes")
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
    if args.enforce_version_lock and not url:
        parser.error("--enforce-version-lock requires --published-url")
    if args.host_on_pages and not url:
        parser.error("--host-on-pages requires --published-url")
    if not args.repository and not args.rollback:
        parser.error("--repository is required")

    try:
        previous, legacy_revision = read_baseline(args.previous, url, args.initialize)
        if previous and previous.get("schema_version") != SCHEMA_VERSION:
            raise ValueError("the current Catalog baseline must be schema 1")
        if args.rollback:
            restored, _legacy = read_baseline(None, url.replace("/catalog.json", "/catalog.previous.json"), False)
            if restored.get("schema_version") != previous.get("schema_version") or restored == previous:
                raise ValueError("rollback snapshot must differ from the current snapshot")
            catalog, blobs = restored, {}
        else:
            catalog, blobs = build_from_sources(
                previous, repository=args.repository, ref=args.ref,
                link_ref=args.link_ref,
                pages=url.removesuffix("/catalog.json") if url else None,
                publish=url is not None,
                host_on_pages=args.host_on_pages,
            )
        previous_digest = {}
        digests = None
        pages_base = url.removesuffix("/catalog.json") if url else ""
        # Production bytes are locked here. Preview builds do not pass this flag.
        if not args.rollback and args.enforce_version_lock:
            previous_digest = load_resource_digests(url)
            digests = current_digests(catalog, blobs)
            reject_version_reuse(previous_digest, digests)
            reject_same_version_bytes(pages_base, previous, catalog, blobs)
        changed = catalog != previous or legacy_revision
        # Identical JSON still needs a republish when a fixed Pages file is gone.
        if url and not changed and published_files_missing(catalog, pages_base):
            changed = True
        if url and changed and (args.host_on_pages or args.rollback):
            if previous:
                validate_catalog(catalog)
            stage_quirks(args.output.parent, pages_base, previous, catalog, blobs)
            if digests is not None:
                write_catalog(args.output.parent / "resource-digests.json", digests)
                if previous_digest:
                    write_catalog(args.output.parent / "resource-digests.previous.json", previous_digest)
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
