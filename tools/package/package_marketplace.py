"""Build and verify a local Marketplace ZIP from the compiled integration."""

import argparse
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import re
import sys
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[2]
DOMAIN = "sonoff_device_hub"
COMPONENT = ROOT / "custom_components" / DOMAIN


def _load_hosting_const():
    """Load runtime/const.py without importing Home Assistant packages."""
    path = COMPONENT / "runtime" / "const.py"
    spec = importlib.util.spec_from_file_location(f"{DOMAIN}_hosting_const", path)
    if spec is None or spec.loader is None:
        raise ValueError(f"unable to load hosting constants from {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
RUNTIME_FILES = (
    "__init__.py",
    "blueprints/__init__.py",
    "blueprints/blueprint_artifact.py",
    "blueprints/blueprint_ha.py",
    "blueprints/blueprint_journal.py",
    "blueprints/blueprint_lifecycle.py",
    "blueprints/blueprint_target.py",
    "cards/__init__.py",
    "cards/card_asset.py",
    "cards/dashboard_cards.py",
    "catalog/__init__.py",
    "catalog/catalog.schema.json",
    "catalog/catalog_contract.py",
    "catalog/card_header.py",
    "catalog/device_images.py",
    "catalog/extensions_source.py",
    "catalog/local_package.py",
    "catalog/public_urls.py",
    "catalog/registry.py",
    "catalog/registry_schema.py",
    "config_flow.py",
    "panel/__init__.py",
    "panel/panel.py",
    "panel/websocket.py",
    "runtime/__init__.py",
    "runtime/const.py",
    "runtime/developer.py",
    "runtime/discovery.py",
    "runtime/events.py",
    "runtime/extension_discovery.py",
    "runtime/extension_notifications.py",
    "runtime/runtime.py",
    "diagnostics.py",
    "brand/icon.png",
    "brand/icon@2x.png",
    "brand/logo.png",
    "brand/logo@2x.png",
    "brand/dark_icon.png",
    "brand/dark_icon@2x.png",
    "brand/dark_logo.png",
    "brand/dark_logo@2x.png",
    "frontend/THIRD_PARTY_LICENSES.md",
    "frontend/panel.js",
    "manifest.json",
    "quirks/__init__.py",
    "quirks/quirk_config.py",
    "quirks/quirk_file.py",
    "quirks/quirk_ha.py",
    "quirks/quirk_lifecycle.py",
    "quirks/quirk_preflight.py",
    "quirks/quirk_source.py",
    "translations/en.json",
    "translations/zh-Hans.json",
    "bundled/extensions.zip",
)


def _bundled_extensions() -> bytes:
    """Build the extensions archive that Hub ships and reads at startup."""
    package_dir = str(Path(__file__).resolve().parent)
    if package_dir not in sys.path:
        sys.path.insert(0, package_dir)
    from package_extensions import archive_bytes

    blob = archive_bytes()
    dest = COMPONENT / "bundled" / "extensions.zip"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(blob)
    return blob


def build_package(version: str, output: Path) -> None:
    """Write one verified integration ZIP for an exact manifest version."""
    if not re.fullmatch(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)", version):
        raise ValueError("version must use X.Y.Z")

    repository = json.loads((ROOT / "hacs.json").read_text(encoding="utf-8"))
    if repository.get("zip_release") is not True or repository.get("filename") != f"{DOMAIN}.zip":
        raise ValueError("hacs.json must enable ZIP delivery and name the integration asset")

    # Read only the explicitly distributed files and verify the source version.
    files = {name: (COMPONENT / name).read_bytes() for name in RUNTIME_FILES if name != "bundled/extensions.zip"}
    files["bundled/extensions.zip"] = _bundled_extensions()
    files["LICENSE"] = (ROOT / "LICENSE").read_bytes()
    manifest = json.loads(files["manifest.json"])
    if manifest["domain"] != DOMAIN or manifest["name"] != repository.get("name"):
        raise ValueError("manifest and repository metadata do not identify the same integration")
    if manifest.get("version") != version:
        raise ValueError("source manifest version must match the proposed tag")
    hosting = _load_hosting_const()
    if manifest.get("documentation") != hosting.DEFAULT_HUB_URL:
        raise ValueError("manifest documentation must match DEFAULT_HUB_URL in runtime/const.py")
    if manifest.get("issue_tracker") != hosting.DEFAULT_HUB_ISSUES_URL:
        raise ValueError("manifest issue_tracker must match DEFAULT_HUB_ISSUES_URL in runtime/const.py")
    files["manifest.json"] = (json.dumps(manifest, indent=2) + "\n").encode()
    if not all(files.values()):
        raise ValueError("runtime files and licenses must be non-empty")

    dest = output / version
    dest.mkdir(parents=True, exist_ok=True)
    asset = dest / repository["filename"]

    # Fixed ZIP timestamps, permissions and order keep repeated builds stable.
    with ZipFile(asset, "w", compression=ZIP_DEFLATED, compresslevel=9) as archive:
        for name, payload in sorted(files.items()):
            item = ZipInfo(name)
            item.create_system = 3
            item.external_attr = 0o100644 << 16
            archive.writestr(item, payload, compress_type=ZIP_DEFLATED, compresslevel=9)

    with ZipFile(asset) as archive:
        if archive.namelist() != sorted(files) or archive.testzip() is not None:
            raise ValueError(f"Unexpected archive structure or checksum failure: {asset}")
        for name, payload in files.items():
            if archive.read(name) != payload:
                raise ValueError(f"Archived bytes differ: {name}")

    digest = sha256(asset.read_bytes()).hexdigest()
    (dest / "SHA256SUMS.txt").write_text(f"{digest}  {asset.name}\n", encoding="ascii")
    print(f"{version} {asset.name} SHA-256 {digest}")
    for name in sorted(files):
        print(f"{len(files[name]):>7}  {name}")


def main() -> None:
    """Build one exact version and check the resulting archive before saving it."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("version", help="Numeric version matching the proposed tag")
    parser.add_argument("--output", type=Path, default=ROOT / "build" / "b-market.1")
    args = parser.parse_args()
    try:
        build_package(args.version, args.output)
    except ValueError as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
