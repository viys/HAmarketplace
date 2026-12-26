"""Validate private developer archives and expose only owned automation YAML."""

import asyncio
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import re
import stat
from tempfile import NamedTemporaryFile
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile, BadZipFile
from zlib import error as ZlibError

from aiohttp import ClientError, ClientTimeout
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from jsonschema import ValidationError

from .catalog_contract import IMAGE_PATH, validate_package_catalog, validate_png
from .registry_schema import CatalogError, MAX_BODY, _decode
from ..blueprints.blueprint_artifact import blueprint_hub_version, verify_blueprint
from ..quirks.quirk_preflight import MAX_QUIRK_BYTES, catalog_quirk_target

MAX_UPLOAD = 32 * 1024 * 1024
MAX_TOTAL = 128 * 1024 * 1024
PUBLIC = "sonoff_device_hub/blueprints"
_LOCAL_ROUTE = "sonoff_device_hub.local_route"


@dataclass
class Package:
    """One validated archive with immutable member bytes and wire metadata."""

    digest: str
    wire: bytes
    data: dict
    files: dict[str, bytes]
    hashes: dict[str, str]

    def read(self, path: str) -> bytes:
        """Check the selected bytes again immediately before use."""
        # Only canonical paths from the validated catalog can resolve.
        raw = self.files.get(path)
        if not raw or self.hashes.get(path) != sha256(raw).hexdigest():
            raise CatalogError("package_invalid")
        return raw

    def blueprints(self) -> dict[str, bytes]:
        """Return public filenames independently of any configured server address."""
        # Do not accept a URL as a filesystem path.
        return {f"{key}.yaml": self.read(f"blueprints/automation/sonoff/{key}.yaml")
                for key in self.data["blueprints"]}


def parse_package(blob: bytes) -> Package:
    """Bound decompression and validate references without extracting archive paths."""
    if not 0 < len(blob) <= MAX_UPLOAD:
        raise CatalogError("too_large")
    try:
        with ZipFile(BytesIO(blob)) as archive:
            items = archive.infolist()
            if len(items) > 2048 or sum(item.file_size for item in items) > MAX_TOTAL:
                raise CatalogError("too_large")
            files = {}
            total = 0
            for item in items:
                path = item.filename
                if (item.orig_filename != path or not re.fullmatch(r"[a-z0-9_./-]+", path)
                        or any(part in {"", ".", ".."} for part in path.split("/"))
                        or item.flag_bits & 1 or path in files
                        or stat.S_IFMT(item.external_attr >> 16) not in {0, stat.S_IFREG}
                        or item.compress_type not in {ZIP_STORED, ZIP_DEFLATED}):
                    raise CatalogError("package_invalid")
                limit = MAX_QUIRK_BYTES if path.endswith(".py") else MAX_BODY
                if not 0 < item.file_size <= limit:
                    raise CatalogError("too_large")
                with archive.open(item) as source:
                    raw = source.read(limit + 1)
                total += len(raw)
                if len(raw) != item.file_size or total > MAX_TOTAL:
                    raise CatalogError("package_invalid")
                if IMAGE_PATH.fullmatch(path):
                    validate_png(raw)
                else:
                    raw.decode("utf-8")
                files[path] = raw
        wire = files.pop("catalog.json")
        doc = _decode(wire)
        data = validate_package_catalog(doc, ignore_unknown=True)
        expected = {entry.get("download_url") or entry.get("import_url")
                    for kind in ("blueprints", "quirks", "dashboard") for entry in doc[kind].values()}
        expected.update(device["image"] for device in doc["devices"] if "image" in device)
        if files.keys() != expected:
            raise CatalogError("package_invalid")
        hashes = {path: sha256(raw).hexdigest() for path, raw in files.items()}
        for entry in doc["blueprints"].values():
            path = entry["import_url"]
            raw = files[path]
            verify_blueprint(raw, size=len(raw), digest=hashes[path])
            if blueprint_hub_version(raw) != entry["version"]:
                raise CatalogError("package_invalid")
        for key, entry in doc["quirks"].items():
            models = {(r["predicates"]["manufacturer"], r["predicates"]["model"])
                      for d in doc["devices"] if key in d.get("quirks", [])
                      for r in d["match_rules"] if r["integration"] == "zha"}
            catalog_quirk_target(files[entry["download_url"]], models)
        return Package(sha256(blob).hexdigest(), wire, data, files, hashes)
    except CatalogError:
        raise
    except (ValueError, BadZipFile, KeyError, TypeError, ValidationError, RuntimeError, ZlibError, EOFError) as error:
        raise CatalogError("package_invalid") from error


def atomic_file(path: Path, raw: bytes) -> None:
    """Expose one complete regular file after a successful flush."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        try:
            # Keep partial writes out of the selected source.
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
            stream.close()
            temp.replace(path)
        finally:
            stream.close()
            temp.unlink(missing_ok=True)


def publish(root: Path, private: Path, package: Package | None) -> None:
    """Reconcile managed static files using a durable per-file recovery record."""
    ledger = private / "public.json"
    if not ledger.exists() and package is None:
        return
    directory = root / "www" / PUBLIC
    if directory.resolve() != root.resolve() / "www" / PUBLIC:
        raise CatalogError("package_conflict")
    owned = json.loads(ledger.read_bytes()) if ledger.exists() else {}
    desired = package.blueprints() if package else {}
    # During recovery either the previous or staged digest can be present.
    pending = dict(owned)
    for name in set(owned) | set(desired):
        if not re.fullmatch(r"[a-z0-9_]+\.yaml", name):
            raise CatalogError("package_conflict")
        path = directory / name
        if path.is_symlink() or (path.exists() and (
                not path.is_file() or path.stat().st_size > MAX_BODY
                or sha256(path.read_bytes()).hexdigest() not in owned.get(name, []))):
            raise CatalogError("package_conflict")
        if name in desired:
            pending[name] = list(set(owned.get(name, [])) | {sha256(desired[name]).hexdigest()})
    atomic_file(ledger, json.dumps(pending).encode())
    for name, raw in desired.items():
        atomic_file(directory / name, raw)
    for name in owned.keys() - desired.keys():
        (directory / name).unlink(missing_ok=True)
    atomic_file(ledger, json.dumps({k: [sha256(v).hexdigest()] for k, v in desired.items()}).encode())


async def async_ensure_local(hass) -> None:
    """Serve config/www at /local when HA started before that directory existed."""
    data = getattr(hass, "data", None)
    config = getattr(hass, "config", None)
    http = getattr(hass, "http", None)
    if data is None or config is None or http is None or not hasattr(http, "async_register_static_paths"):
        return
    if data.get(_LOCAL_ROUTE):
        return
    www = Path(config.path("www"))
    if not await hass.async_add_executor_job(www.is_dir):
        return
    from homeassistant.components.http import StaticPathConfig
    try:
        # cache_headers=False keeps a replaced blueprint visible to the importer.
        await http.async_register_static_paths([StaticPathConfig("/local", str(www), False)])
    except Exception:
        # Frontend already owns /local when www existed at process start.
        pass
    data[_LOCAL_ROUTE] = True


async def check_static(hass, package: Package, key: str) -> str:
    """Require a fresh, direct response from the configured HA instance."""
    try:
        url = package.data["blueprints"][key]["import_url"]
        expected = package.read(f"blueprints/automation/sonoff/{key}.yaml")
        # Never follow a redirect to a different host or accept cached old bytes.
        async with async_get_clientsession(hass).get(
            url, allow_redirects=False, timeout=ClientTimeout(total=8), headers={"Cache-Control": "no-cache"},
        ) as response:
            if response.status != 200 or await response.content.readexactly(len(expected)) != expected or await response.content.read(1):
                raise CatalogError("package_static")
        return url
    except (KeyError, ClientError, TimeoutError, asyncio.IncompleteReadError, OSError) as error:
        raise CatalogError("package_static") from error
