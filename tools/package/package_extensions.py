"""Build a portable, fully resolved test source from the working tree."""

import argparse
from hashlib import sha256
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

from jsonschema import ValidationError
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "catalog"))
import generate_catalog as gen
import catalog_sources as sources
from catalog_contract import validate_package_catalog


def build(overrides: list[str]) -> tuple[dict, dict[str, bytes]]:
    """Resolve all declared resources and fail closed on unavailable upstream files."""
    root = gen.REPO_ROOT
    pins = gen.load_yaml(root / "quirks/catalog.yaml")
    cards = gen.load_cards(root / "dashboard/catalog.yaml")
    local = {}
    for item in overrides:
        key, _, path = item.partition("=")
        if key not in pins or key in local or not path:
            raise ValueError(f"unknown, duplicate or incomplete override: {key}")
        local[key] = Path(path)
    doc = gen.build_catalog({}, {})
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
        print(f"{key}: {local.get(key, pin['commit'])}", flush=True)
        if key in local:
            raw = local[key].read_bytes()
            sources.check_registration(key, raw, models)
        else:
            _, raw = sources.resolve_quirk(key, pin, models)
        path = sources.quirk_artifact(key, pin)
        doc["quirks"][key] = {"download_url": path, "version": pin["version"]}
        files[path] = raw
    for key, source in cards.items():
        print(f"{key}: {source.get('repository', 'sonoff')}", flush=True)
        card = sources.resolve_card(key, source, {}, root)
        if "repository" in source:
            release = card.get("release")
            if not release:
                raise ValueError(f"{key}: no allowed release")
            raw = sources.download(release["url"])
            if sha256(raw).hexdigest() in source.get("blocked_sha256", []):
                raise ValueError(f"{key}: blocked asset")
            path = f"dashboard/upstream/{key}.js"
            version = card.get("version", release["tag"])
        else:
            path = f"dashboard/sonoff/{key}.js"
            raw = (root / "dashboard/sonoff" / card["asset"]).read_bytes()
            version = card["version"]
        files[path] = raw
        doc["dashboard"][key] = dict(title=card["title"], integrations=card["integrations"],
                                      version=version, download_url=path)
    for path, raw in files.items():
        if not 0 < len(raw) <= sources.MAX_DOWNLOAD:
            raise ValueError(f"invalid size: {path}")
        raw.decode("utf-8")
    doc["built_at"] = gen.utc_second()
    validate_package_catalog(doc)
    return doc, files


def export(directory: Path, overrides: list[str]) -> Path:
    """Publish a verified ZIP and replace the companion catalog only on success."""
    doc, files = build(overrides)
    stamp = doc["built_at"].replace("-", "").replace(":", "")
    directory.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=directory) as folder:
        catalog = Path(folder) / "catalog.json"
        gen.write_catalog(catalog, doc)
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
    parser.add_argument("--output-dir", type=Path, default=gen.REPO_ROOT.parent / "build/local-extensions")
    args = parser.parse_args()
    try:
        # Keep publication directories and integration packaging separate.
        print(export(args.output_dir, args.quirk))
    except (ValueError, OSError, ValidationError, SyntaxError, KeyError, yaml.YAMLError) as error:
        parser.error(str(error))
    return 0


if __name__ == "__main__":
    sys.exit(main())
