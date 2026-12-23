"""Publish Production alone or preserve both Pages prefixes with --preview-url.

Omitting the preview URL excludes Preview from deployment, backup and recovery.
"""

from __future__ import annotations

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import sys
import time
from urllib.error import HTTPError

from catalog_sources import download, pages_relative
from catalog_contract import IMAGE_PATH, validate_png


SKIP_FILES = {"changed.txt", "acceptance.json", "rollback.json"}
SKIP_DIRS = {"preview", "previous-site"}
_HOSTED_FIELDS = (("blueprints", "import_url"), ("quirks", "download_url"), ("dashboard", "download_url"))
OPTIONAL_FILES = ("catalog.previous.json", "resource-digests.json", "LICENSE")


def _write(root: Path, relative: str, raw: bytes) -> None:
    """Write one file underneath a Pages prefix."""
    path = Path(relative)
    if not relative or path.is_absolute() or ".." in path.parts:
        raise ValueError(f"unsafe pages path: {relative}")
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(raw)


def _optional(url: str) -> bytes | None:
    """Read a companion file. Only a 404 means the file is intentionally absent."""
    try:
        return download(url)
    except HTTPError as error:
        error.close()
        if error.code == 404:
            return None
        raise ValueError(f"could not read {url}") from error
    except OSError as error:
        raise ValueError(f"could not read {url}") from error


class PublishedMismatch(ValueError):
    """The live endpoint returned different bytes or a confirmed missing file."""


def _required(url: str) -> bytes:
    """Read a file the published catalog promises to serve."""
    try:
        return download(url)
    except (HTTPError, OSError, ValueError) as error:
        if isinstance(error, HTTPError):
            error.close()
            if error.code == 404:
                raise PublishedMismatch(f"missing published file: {url}") from error
        raise ValueError(f"could not read {url}") from error


def _hosted_paths(document: dict, base: str) -> list[str]:
    """List the files one catalog serves from this Pages prefix."""
    paths = []
    for section, field in (*_HOSTED_FIELDS, ("devices", "image")):
        entries = document.get(section) or {}
        if isinstance(entries, dict):
            values = list(entries.values())
        elif isinstance(entries, list):
            values = entries
        else:
            raise ValueError(f"catalog {section} must be an object")
        for entry in values:
            if not isinstance(entry, dict):
                raise ValueError(f"invalid {section} entry")
            relative = pages_relative(base, entry.get(field))
            if relative and field == "image" and not IMAGE_PATH.fullmatch(relative):
                raise ValueError("invalid hosted image path")
            if relative and relative not in paths:
                paths.append(relative)
    return paths


def snapshot_changed(source: Path) -> bool:
    """Read the acceptance flag written beside catalog.json."""
    flag = source / "changed.txt"
    if not flag.is_file():
        raise ValueError("snapshot is missing changed.txt")
    value = flag.read_text(encoding="ascii").strip()
    if value not in {"true", "false"}:
        raise ValueError("changed.txt must be true or false")
    return value == "true"


def read_source(source: Path) -> dict[str, bytes]:
    """Read a snapshot without its CI metadata or a nested preview prefix."""
    files = {}
    for path in source.rglob("*"):
        if not path.is_file():
            continue
        relative = path.relative_to(source).as_posix()
        parts = relative.split("/")
        if parts[0] in SKIP_DIRS or parts[-1] in SKIP_FILES or ".." in parts:
            continue
        files[relative] = path.read_bytes()
    if "catalog.json" not in files:
        raise ValueError("snapshot is missing catalog.json")
    return files


def preserve_prefix(catalog_url: str) -> dict[str, bytes] | None:
    """Copy one live prefix. A 404 catalog leaves that prefix absent."""
    if not catalog_url.endswith("/catalog.json"):
        raise ValueError("pages URL must end in /catalog.json")
    try:
        raw = download(catalog_url)
    except HTTPError as error:
        error.close()
        if error.code == 404:
            return None
        raise ValueError(f"could not read {catalog_url}") from error
    except OSError as error:
        raise ValueError(f"could not read {catalog_url}") from error
    document = json.loads(raw)
    if not isinstance(document, dict):
        raise ValueError(f"catalog is not an object: {catalog_url}")
    base = catalog_url.removesuffix("/catalog.json")
    files = {"catalog.json": raw}
    for name in OPTIONAL_FILES:
        body = _optional(f"{base}/{name}")
        if body is None:
            continue
        files[name] = body
    # Historical metadata may reference retired files. Only the live catalog owns paths.
    for relative in _hosted_paths(document, base):
        files[relative] = _required(f"{base}/{relative}")
    return files


def _write_site(destination: Path, root: dict[str, bytes], preview: dict[str, bytes]) -> None:
    """Replace destination with one complete site tree."""
    if destination.exists():
        shutil.rmtree(destination)
    for relative, raw in root.items():
        _write(destination, relative, raw)
    for relative, raw in preview.items():
        _write(destination / "preview", relative, raw)


def merge(*, update: str, source: Path, production_url: str, preview_url: str | None, destination: Path,
          require_counterpart: bool = False) -> bool:
    """Build a site that changes only the requested prefix."""
    if update not in {"production", "preview"}:
        raise ValueError("update must be production or preview")
    if not snapshot_changed(source):
        return False
    source_files = read_source(source)
    current_url = preview_url if update == "preview" else production_url
    _check_tree(source_files, current_url)

    # Back up only the prefixes included in this deployment.
    root = preserve_prefix(production_url) or {}
    preview = (preserve_prefix(preview_url) or {}) if preview_url else {}
    # An automatic deploy replaces the whole site, even when updating just one prefix.
    if require_counterpart and not (root if update == "preview" else preview):
        raise ValueError("cannot preserve the other Pages prefix")
    previous = preview if update == "preview" else root
    for files, url in ((root, production_url), (preview, preview_url)):
        if files:
            _check_tree(files, url)
    if update == "production" and "resource-digests.json" in source_files:
        # Refuse a stale decision if the baseline changed during preparation.
        baseline = source_files.get("catalog.previous.json")
        if bool(root) != bool(baseline) or (root and json.loads(root["catalog.json"]) != json.loads(baseline)):
            raise ValueError("production changed during preparation")
    if previous:
        backup = source / "previous-site"
        _write_site(backup, root, preview)
        hashes = {path.relative_to(backup).as_posix(): sha256(path.read_bytes()).hexdigest()
                  for path in backup.rglob("*") if path.is_file()}
        (source / "rollback.json").write_text(json.dumps({"update": update, "files": hashes}),
                                             encoding="utf-8")
    elif (source / "catalog.previous.json").exists():
        raise ValueError("previously published catalog is unavailable")
    if update == "preview":
        source_files.pop("catalog.previous.json", None)
        preview = source_files
    else:
        root = source_files
    _write_site(destination, root, preview)
    return True


def _check_tree(files: dict[str, bytes], catalog_url: str) -> None:
    """Reject missing hosted resources and conflicts with the published digest lock."""
    catalog = json.loads(files["catalog.json"])
    base = catalog_url.removesuffix("/catalog.json")
    for relative in _hosted_paths(catalog, base):
        if not files.get(relative):
            raise ValueError(f"incomplete site: missing {relative}")
        if IMAGE_PATH.fullmatch(relative):
            validate_png(files[relative])
    if "resource-digests.json" not in files:
        return
    digests = json.loads(files["resource-digests.json"])
    for section, field in _HOSTED_FIELDS:
        for key, item in catalog.get(section, {}).items():
            path = pages_relative(base, item.get(field))
            if path is None:
                continue
            expected = digests.get(section, {}).get(key, {})
            if expected.get("sha256") != sha256(files[path]).hexdigest():
                raise ValueError(f"resource digest mismatch: {path}")


def rollback(*, update: str, source: Path, production_url: str, preview_url: str | None, destination: Path) -> None:
    """Restore the exact pre-deploy site without reading from the failed deployment."""
    manifest = source / "rollback.json"
    if not manifest.is_file():
        raise ValueError("no previous snapshot to restore")
    record = json.loads(manifest.read_bytes())
    if update not in {"production", "preview"} or record["update"] != update:
        raise ValueError("rollback environment mismatch")
    root, preview = {}, {}
    backup = source / "previous-site"
    # Rebuild strictly from the saved inventory so newly added paths cannot leak through.
    for relative, digest in record["files"].items():
        # Older snapshots may also contain a retired Preview tree.
        if not preview_url and relative.startswith("preview/"):
            continue
        path = backup / relative
        if not path.resolve().is_relative_to(backup.resolve()) or not path.is_file():
            raise ValueError(f"invalid rollback file: {relative}")
        raw = path.read_bytes()
        if sha256(raw).hexdigest() != digest:
            raise ValueError(f"rollback checksum mismatch: {relative}")
        if relative.startswith("preview/"):
            preview[relative.removeprefix("preview/")] = raw
        else:
            root[relative] = raw
    if not (preview if update == "preview" else root):
        raise ValueError("empty rollback snapshot")
    for files, url in ((root, production_url), (preview, preview_url)):
        if files:
            _check_tree(files, url)
    _write_site(destination, root, preview)


def verify_published(catalog_url: str, source: Path) -> None:
    """Require the live prefix to match the snapshot that was just deployed."""
    expected = (source / "catalog.json").read_bytes()
    if _required(catalog_url) != expected:
        raise PublishedMismatch("published catalog does not match the accepted snapshot")
    base = catalog_url.removesuffix("/catalog.json")
    document = json.loads(expected)
    for relative in _hosted_paths(document, base):
        if _required(f"{base}/{relative}") != (source / relative).read_bytes():
            raise PublishedMismatch(f"published file does not match the accepted snapshot: {relative}")
    digest = source / "resource-digests.json"
    if digest.is_file() and _required(f"{base}/resource-digests.json") != digest.read_bytes():
        raise PublishedMismatch("published resource digests do not match the accepted snapshot")


def verify_until(catalog_url: str, source: Path, attempts: int, sleep=None) -> None:
    """Retry the live check so a Pages propagation delay is not reported as success or failure too early."""
    if attempts < 1:
        raise ValueError("attempts must be positive")
    last = None
    mismatches = 0
    for attempt in range(attempts):
        try:
            verify_published(catalog_url, source)
            return
        except (OSError, ValueError) as error:
            last = error
            mismatches = mismatches + 1 if isinstance(error, PublishedMismatch) else 0
            if attempt + 1 < attempts:
                (sleep or time.sleep)(10)
    # Network, local I/O and runner errors must never authorize a deployment.
    if mismatches >= min(2, attempts):
        raise last
    raise ValueError(f"could not verify published site: {last}") from last


def _record(changed: bool) -> None:
    """Expose the deploy decision to the calling workflow."""
    print(f"changed={str(changed).lower()}")
    if output := os.environ.get("GITHUB_OUTPUT"):
        with open(output, "a", encoding="utf-8") as stream:
            stream.write(f"changed={str(changed).lower()}\n")


def main(argv=None) -> int:
    """Merge, restore, or verify one Pages prefix."""
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--update", choices=("production", "preview"))
    mode.add_argument("--rollback", choices=("production", "preview"))
    mode.add_argument("--verify", action="store_true")
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--destination", type=Path)
    parser.add_argument("--production-url")
    parser.add_argument("--preview-url")
    parser.add_argument("--require-counterpart", action="store_true",
                        help="Abort automatic deployments if the other prefix is missing")
    parser.add_argument("--url", help="Catalog URL checked by --verify")
    parser.add_argument("--attempts", type=int, default=6)
    args = parser.parse_args(argv)
    try:
        if args.verify:
            if not args.url:
                parser.error("--verify requires --url")
            try:
                verify_until(args.url, args.source, args.attempts)
            except PublishedMismatch:
                if (args.source / "rollback.json").is_file() and (output := os.environ.get("GITHUB_OUTPUT")):
                    with open(output, "a", encoding="utf-8") as stream:
                        stream.write("restore=true\n")
                raise
            print("verified")
            return 0
        if not args.destination or not args.production_url:
            parser.error("a site update requires --destination and --production-url")
        if (args.update == "preview" or args.rollback == "preview" or args.require_counterpart) and not args.preview_url:
            parser.error("preview operations and --require-counterpart require --preview-url")
        if args.rollback:
            rollback(update=args.rollback, source=args.source, production_url=args.production_url,
                     preview_url=args.preview_url, destination=args.destination)
            _record(True)
            return 0
        changed = merge(update=args.update, source=args.source, production_url=args.production_url,
                        require_counterpart=args.require_counterpart,
                        preview_url=args.preview_url, destination=args.destination)
        _record(changed)
        return 0
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as error:
        if args.destination and args.destination.exists() and not args.verify:
            shutil.rmtree(args.destination, ignore_errors=True)
        print(f"ERROR: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
