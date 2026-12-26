"""Build a portable, fully resolved test source from the working tree."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys
from io import BytesIO
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

from jsonschema import ValidationError
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "catalog"))
import generate_catalog as gen
import catalog_sources as sources
from catalog_contract import validate_package_catalog


CACHE_ROOT = gen.REPO_ROOT.parent / ".cache/extensions"


def upstream(key: str, source: dict, mode: str, models: set | None = None) -> tuple[bytes, str]:
    """Reuse one verified upstream file or resolve it with the publication checks."""
    # Cosmetic changes do not affect upstream identity. Recheck blocklists on every hit.
    quirk = models is not None
    kind = "quirks" if quirk else "dashboard"
    ignored = {"version"} if quirk else {"title", "author", "license", "integrations", "blocked_tags", "blocked_sha256"}
    identity = {k: v for k, v in source.items() if k not in ignored}
    origin = json.dumps([kind, key, identity], sort_keys=True).encode()
    cache = CACHE_ROOT / kind / (sha256(origin).hexdigest() + ".cache")
    limit = sources.MAX_QUIRK_BYTES if quirk else sources.MAX_DOWNLOAD
    hit = False
    if mode != "refresh":
        try:
            # Bound the header and payload, and bind the release tag to the checksum.
            with cache.open("rb") as stream:
                digest = stream.readline(66)
                label = stream.readline(66)
                raw = stream.read(limit + 1)
            tag = label.decode("ascii").removesuffix("\n")
            hit = (0 < len(raw) <= limit and label.endswith(b"\n")
                   and digest == sha256(origin + label + raw).hexdigest().encode() + b"\n"
                   and (tag == "" if quirk else bool(sources.RELEASE_TAG.fullmatch(tag)))
                   and tag not in source.get("blocked_tags", [])
                   and sha256(raw).hexdigest() not in source.get("blocked_sha256", []))
        except (OSError, UnicodeError):
            pass
    if hit:
        if quirk:
            sources.check_registration(key, raw, models)
    elif mode == "offline":
        raise ValueError(f"{key}: missing, invalid or blocked offline cache. Run online to populate it.")
    else:
        if quirk:
            _, raw = sources.resolve_quirk(key, source, models)
            tag = ""
        else:
            release = sources.resolve_card(key, source, {}, gen.REPO_ROOT).get("release")
            if not release:
                raise ValueError(f"{key}: no allowed release")
            tag = release["tag"]
            raw = sources.download(release["url"])
            if sha256(raw).hexdigest() in source.get("blocked_sha256", []):
                raise ValueError(f"{key}: blocked asset")
        # Replace the whole entry atomically so interrupted downloads keep the old file.
        raw.decode("utf-8")
        label = (tag + "\n").encode()
        cache.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=cache.parent) as folder:
            pending = Path(folder) / "entry"
            pending.write_bytes(sha256(origin + label + raw).hexdigest().encode() + b"\n" + label + raw)
            pending.replace(cache)
    print(f"{key}: {source.get('commit') if quirk else tag} [{'cache' if hit else 'download'}]", flush=True)
    version = tag.removeprefix("v")
    return raw, version if sources.SEMVER.fullmatch(version) else tag


def build(overrides: list[str], *, mode: str = "auto") -> tuple[dict, dict[str, bytes]]:
    """Resolve all declared resources and fail closed on unavailable upstream files."""
    root = gen.REPO_ROOT
    devices, pins, cards = gen.load_sources(root)
    local = {}
    for item in overrides:
        key, _, path = item.partition("=")
        if key not in pins or key in local or not path:
            raise ValueError(f"unknown, duplicate or incomplete override: {key}")
        local[key] = Path(path)
    doc = gen.build_catalog(pins, cards, devices)
    doc["schema_version"] = gen.SCHEMA_VERSION
    files = {}
    for key, entry in doc["blueprints"].items():
        path = "blueprints/" + entry.pop("path")
        entry["import_url"] = path
        files[path] = (root / path).read_bytes()
        if yaml.load(files[path], Loader=gen.BlueprintLoader)["blueprint"].get("domain") != "automation":
            raise ValueError(f"{key}: expected automation")
    for key, pin in pins.items():
        models = {(r["predicates"]["manufacturer"], r["predicates"]["model"])
                  for device in doc["devices"] if key in device["quirks"]
                  for r in device["match_rules"] if r["integration"] == "zha"}
        # An override bypasses network resolution only for its own ID.
        if key in local:
            print(f"{key}: {local[key]}", flush=True)
            raw = local[key].read_bytes()
            sources.check_registration(key, raw, models)
        else:
            raw, _ = upstream(key, pin, mode, models)
        path = sources.quirk_artifact(key, pin)
        doc["quirks"][key] = {"download_url": path, "version": pin["version"]}
        files[path] = raw
    sources.check_quirk_overlaps(doc['quirks'], files)
    for key, source in cards.items():
        card = sources.resolve_card(key, source, {}, root)
        path = f"dashboard/sonoff/{key}.js"
        raw = (root / "dashboard/sonoff" / card["asset"]).read_bytes()
        version = card["version"]
        files[path] = raw
        entry = dict(title=source["title"], integrations=source["integrations"],
                     version=version, download_url=path)
        if source.get("description"):
            entry["description"] = source["description"]
        doc["dashboard"][key] = entry
    for path, raw in files.items():
        if not 0 < len(raw) <= sources.MAX_DOWNLOAD:
            raise ValueError(f"invalid size: {path}")
        raw.decode("utf-8")
    files.update(gen.device_images(doc["devices"]))
    doc["built_at"] = gen.utc_second()
    validate_package_catalog(doc)
    return doc, files


def archive_bytes(overrides: list[str] | None = None, *, mode: str = "auto") -> bytes:
    """Return one verified extensions ZIP, including its catalog.json member."""
    doc, files = build(overrides or [], mode=mode)
    files["catalog.json"] = (json.dumps(doc, sort_keys=True, ensure_ascii=False, indent=2) + "\n").encode()
    archive = BytesIO()
    with ZipFile(archive, "w", ZIP_DEFLATED) as output:
        for path, raw in files.items():
            output.writestr(path, raw)
    blob = archive.getvalue()
    with ZipFile(BytesIO(blob)) as check:
        if set(check.namelist()) != files.keys() or any(check.read(key) != raw for key, raw in files.items()):
            raise ValueError("package verification failed")
    return blob


def export(directory: Path, overrides: list[str], *, mode: str = "auto") -> Path:
    """Publish a verified ZIP and replace the companion catalog only on success."""
    doc, files = build(overrides, mode=mode)
    stamp = doc["built_at"].replace("-", "").replace(":", "")
    directory.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=directory) as folder:
        catalog = Path(folder) / "catalog.json"
        gen.write_catalog(catalog, doc, indent=2)
        files["catalog.json"] = catalog.read_bytes()
        archive = Path(folder) / "source.zip"
        with ZipFile(archive, "w", ZIP_DEFLATED) as output:
            for path, raw in files.items():
                output.writestr(path, raw)
        with ZipFile(archive) as check:
            if set(check.namelist()) != files.keys() or any(check.read(k) != v for k, v in files.items()):
                raise ValueError("package verification failed")
        # Reserve the name exclusively, including on filesystems without hard links.
        sequence = 0
        while True:
            suffix = f"-{sequence}" if sequence else ""
            target = directory / f"sonoff-extensions-local-{stamp}{suffix}.zip"
            try:
                target.touch(exist_ok=False)
                break
            except FileExistsError:
                sequence += 1
        try:
            archive.replace(target)
            catalog.replace(directory / catalog.name)
        except OSError:
            target.unlink()
            raise
    return target


def main() -> int:
    """Run the independent developer package command."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--quirk", action="append", default=[], metavar="ID=PATH")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--refresh", dest="mode", action="store_const", const="refresh",
                       help="Revalidate upstream Quirks and fetch current Dashboard releases")
    modes.add_argument("--offline", dest="mode", action="store_const", const="offline",
                       help="Use only cached upstream files and local resources")
    parser.set_defaults(mode="auto")
    parser.add_argument("--output-dir", type=Path, default=gen.REPO_ROOT.parent / "build/local-extensions")
    args = parser.parse_args()
    try:
        # Keep publication directories and integration packaging separate.
        print(export(args.output_dir, args.quirk, mode=args.mode))
    except (ValueError, OSError, ValidationError, SyntaxError, KeyError, yaml.YAMLError) as error:
        parser.error(str(error))
    return 0


if __name__ == "__main__":
    sys.exit(main())
