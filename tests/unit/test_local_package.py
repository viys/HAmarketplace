"""Exercise ZIP boundaries, commit recovery and the native handoff offline."""

import asyncio
import json
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, MagicMock, patch
from zipfile import ZipFile, ZipInfo

from homeassistant.exceptions import Unauthorized

from custom_components.sonoff_device_hub.catalog.device_images import DeviceImages, image_id
from custom_components.sonoff_device_hub.catalog.local_package import check_static, parse_package, publish
from custom_components.sonoff_device_hub.catalog.registry import Registry, pasted_package_paths
from custom_components.sonoff_device_hub.panel.websocket import PackageUploadView
from custom_components.sonoff_device_hub.catalog.registry_schema import CatalogError
from custom_components.sonoff_device_hub.runtime.events import EventLog

KEY = "test_contact_link"
BLUEPRINT = Path("tests/fixtures/blueprints/v1.yaml")
PATH = f"blueprints/automation/sonoff/{KEY}.yaml"
REG = "custom_components.sonoff_device_hub.catalog.registry."
STATIC = "custom_components.sonoff_device_hub.catalog.local_package."


def fixture(extra=None, change=b"", wire=None, include_payload=True, image=None, art=None):
    """Generate a fully local source with one native blueprint."""
    # Use the synthetic automation with !input placeholders.
    raw = BLUEPRINT.read_bytes() + change
    import re
    version = re.search(rb"version:\s*(\d+\.\d+\.\d+)", raw)[1].decode()
    doc = {"schema_version": 1, "built_at": "2025-01-01T00:00:00Z", "devices": [{
        "id": "demo", "manufacturer": "SONOFF", "model": ["X"], "blueprints": {KEY: ["zha"]}, "quirks": [],
        "match_rules": [{"id": "demo", "integration": "zha", "predicates": {"manufacturer": "SONOFF", "model": "X"}}],
    }], "dashboard": {}, "quirks": {}, "blueprints": {KEY: {"version": version, "import_url": PATH}}}
    if image:
        doc["devices"][0]["image"] = image
    output = BytesIO()
    with ZipFile(output, "w") as archive:
        # Keep ZIP timestamps deterministic when comparing repeated fixture builds.
        archive.writestr(ZipInfo("catalog.json"), wire or json.dumps(doc))
        if include_payload:
            archive.writestr(ZipInfo(PATH), raw)
        if extra:
            archive.writestr(extra, b"x")
        if art:
            archive.writestr(ZipInfo("devices/images/demo.png"), art)
    return output.getvalue()


class PackageTests(IsolatedAsyncioTestCase):
    """Exercise the same Registry source transitions as the panel."""

    def setUp(self):
        """Use an isolated HA config and deterministic internal URL."""
        # No network traffic or live config is permitted.
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.root / ".storage/catalog"
        self.hass = SimpleNamespace(async_add_executor_job=asyncio.to_thread)
        self.registry = Registry(self.hass, self.path, EventLog(), mode="bundled")
        self.registry.developer = True
        self.enterContext(patch("homeassistant.helpers.network.get_url", return_value="http://127.0.0.1:18123"))
        self.check = self.enterContext(patch(REG + "check_static", new_callable=AsyncMock))
        self.file = self.root / "www/sonoff_device_hub/blueprints" / f"{KEY}.yaml"

    def stage(self, change=b"", lifetime=60):
        """Bind preview to a single owner and generation."""
        # Separate wire identity from member identity.
        blob = fixture(change=change)
        self.registry.preview = ("admin", "token", self.registry.source_generation, monotonic()+lifetime,
                                 parse_package(blob), blob)

    def test_invalid(self):
        """Reject ambiguous archives before publishing anything."""
        # Include special file attributes and a missing resource.
        link = ZipInfo("link")
        link.external_attr = 0o120777 << 16
        for name in ("../bad", "/bad", "C:/bad", "foo\\bar", "extra.py", "Catalog.json", link):
            with self.subTest(name=name), self.assertRaises(CatalogError):
                parse_package(fixture(name))
        with self.assertRaises(CatalogError):
            parse_package(fixture(wire=b'{"devices":[],"devices":[]}'))
        with patch(STATIC+"MAX_TOTAL", 10), self.assertRaises(CatalogError):
            parse_package(fixture())
        with self.assertRaises(CatalogError):
            parse_package(b"invalid")
        self.assertFalse(self.file.exists())
        with self.assertRaises(CatalogError):
            parse_package(fixture(include_payload=False))
        encrypted = ZipInfo("catalog.json")
        encrypted.flag_bits = 1
        output = BytesIO()
        with ZipFile(output, "w") as archive:
            archive.writestr(encrypted, b"{}")
        with self.assertRaises(CatalogError):
            parse_package(output.getvalue())
        with patch("urllib.request.urlopen", side_effect=AssertionError("network")):
            with self.assertRaises(CatalogError):
                parse_package(b"not-a-zip")

    def test_unknown_catalog_fields_are_ignored(self):
        """A later package field must not stop Hub from reading a valid ZIP."""
        blob = fixture()
        with ZipFile(BytesIO(blob)) as archive:
            document = json.loads(archive.read("catalog.json"))
            payload = archive.read(PATH)
        document["future_root"] = True
        document["devices"][0]["note"] = "ignored"
        output = BytesIO()
        with ZipFile(output, "w") as archive:
            archive.writestr(ZipInfo("catalog.json"), json.dumps(document))
            archive.writestr(ZipInfo(PATH), payload)
        package = parse_package(output.getvalue())
        self.assertNotIn("future_root", package.data)
        self.assertNotIn("note", package.data["devices"][0])

    async def test_offline_image_is_private_and_must_be_referenced(self):
        """Only the active package may supply the exact declared binary member."""
        path = "devices/images/demo.png"
        raw = Path("tests/fixtures/device.png").read_bytes()
        for blob in (fixture(image=path), fixture(art=raw), fixture(image=path, art=b"not a PNG"),
                     fixture(image="devices/images/../demo.png", art=raw)):
            with self.assertRaises(CatalogError):
                parse_package(blob)
        blob = fixture(image=path, art=raw)
        package = parse_package(blob)
        self.assertTrue(pasted_package_paths(package.wire))
        self.registry.preview = ("admin", "token", self.registry.source_generation, monotonic()+900, package, blob)
        await self.registry.async_activate("admin", "token")
        with patch("custom_components.sonoff_device_hub.catalog.device_images._fetch_bytes") as fetch:
            key = image_id(self.registry.source_key, path)
            self.assertEqual(await DeviceImages(self.registry).async_read(key), raw)
            fetch.assert_not_called()
        self.assertFalse(list((self.root / "www").rglob("*.png")))

    async def test_non_admin_upload_is_rejected(self):
        """The upload route refuses a signed-in user who is not an administrator."""
        request = {"hass_user": SimpleNamespace(is_admin=False)}
        with self.assertRaises(Unauthorized):
            await PackageUploadView().post(request)

    async def test_paste_relative_paths_use_zip(self):
        """Pasting a package catalog points the administrator at Local ZIP."""
        pasted = json.dumps({"blueprints": {KEY: {"version": "1.0.0", "import_url": PATH}}})
        self.assertTrue(pasted_package_paths(pasted.encode()))
        self.assertFalse(pasted_package_paths(b'{"blueprints":{"demo":{"import_url":"https://example.com/a.yaml"}}}'))

    async def test_owner_expiry_and_cancel(self):
        """Require the same admin, valid deadline and live generation."""
        # Other admins cannot activate or discard this preview.
        self.stage()
        self.registry.cancel_preview("token", "other")
        self.assertIsNotNone(self.registry.preview)
        with self.assertRaises(CatalogError):
            await self.registry.async_activate("other", "token")
        self.registry.cancel_preview("token", "admin")
        self.assertIsNone(self.registry.preview)
        self.stage(lifetime=-1)
        with self.assertRaises(CatalogError):
            await self.registry.async_activate("admin", "token")
        self.stage()
        self.registry.source_generation += 1
        with self.assertRaises(CatalogError):
            await self.registry.async_activate("admin", "token")
        self.assertFalse(self.file.exists())

    async def test_recovery(self):
        """Persist provenance and recover a failed same-version replacement."""
        self.stage()
        await self.registry.async_activate("admin", "token")
        options = self.registry.source_options()
        old = self.file.read_bytes()
        self.assertEqual(self.registry.status()["built_at"], "2025-01-01T00:00:00Z")
        self.assertTrue(self.registry.status()["imported_at"].endswith("Z"))
        self.assertTrue(self.registry.catalog.data["blueprints"][KEY]["import_url"].startswith("http://127.0.0.1:18123/"))
        self.stage(b"\n# second\n")
        self.check.side_effect = CatalogError("package_static")
        with self.assertRaises(CatalogError):
            await self.registry.async_activate("admin", "token")
        self.assertEqual(self.file.read_bytes(), old)
        self.assertEqual(options, self.registry.source_options())
        # Simulate a crash between publication and the source pointer commit.
        publish(self.root, self.registry.package_dir, parse_package(fixture(change=b"\n# staged\n")))
        restored = Registry(self.hass, self.path, EventLog(), mode="package")
        restored.developer = True
        await restored.async_restore_source(options)
        self.assertEqual(restored.source_options(), options)
        self.assertEqual(self.file.read_bytes(), old)
        self.assertEqual((await restored.async_refresh())["source_mode"], "package")
        self.assertEqual(list((self.root/"www").rglob("*.*")), [self.file])
        (restored.package_dir / (restored.package.digest + ".zip")).write_bytes(b"bad")
        broken = Registry(self.hass, self.path, EventLog())
        broken.developer = True
        from support.bundled_package import write_bundled_package
        bundled = self.root / "bundled" / "extensions.zip"
        write_bundled_package(bundled)
        with patch(REG + "bundled_archive_path", return_value=bundled):
            await broken.async_restore_source(options)
        self.assertEqual(broken.mode, "bundled")
        self.assertTrue(broken.allow_install)
        publish(self.root, restored.package_dir, None)
        self.assertFalse(self.file.exists())

    async def test_static(self):
        """Reject redirects, mismatched bytes and unavailable TLS endpoints."""
        self.stage()
        package = self.registry.preview[4]
        self.registry._bind_package(package)
        # A URL from HA is the only permitted request destination.
        with patch(STATIC+"async_get_clientsession") as client:
            response = client.return_value.get.return_value.__aenter__.return_value
            response.status = 200
            response.content.readexactly = AsyncMock(return_value=package.read(PATH))
            response.content.read = AsyncMock(return_value=b"")
            self.assertIn(":18123/local/", await check_static(self.hass, package, KEY))
            response.content.readexactly.return_value = b"old"
            with self.assertRaises(CatalogError):
                await check_static(self.hass, package, KEY)
            response.status = 302
            with self.assertRaises(CatalogError):
                await check_static(self.hass, package, KEY)
            response.status = 404
            with self.assertRaises(CatalogError):
                await check_static(self.hass, package, KEY)
            client.return_value.get.side_effect = OSError("TLS")
            with self.assertRaises(CatalogError):
                await check_static(self.hass, package, KEY)

    def test_ownership(self):
        """Do not overwrite unrelated files or follow symlinked directories."""
        self.file.parent.mkdir(parents=True)
        self.file.write_bytes(b"user")
        with self.assertRaises(CatalogError):
            publish(self.root, self.registry.package_dir, parse_package(fixture()))
        self.assertEqual(self.file.read_bytes(), b"user")
        # A link to an otherwise valid user file must also fail.
        self.file.rename(self.root/"file")
        self.file.symlink_to(self.root/"file")
        with self.assertRaises(CatalogError):
            publish(self.root, self.registry.package_dir, parse_package(fixture()))

    async def test_timeout_and_write_failure_keep_the_previous_source(self):
        """A hung self-check or a failed publish restores the last committed package."""
        self.stage()
        await self.registry.async_activate("admin", "token")
        committed = self.registry.source_options()
        self.stage(b"\n# replacement\n")

        async def hang(*_args, **_kwargs):
            await asyncio.sleep(30)

        self.check.side_effect = hang
        real_timeout = asyncio.timeout
        with patch(REG + "asyncio.timeout", lambda _seconds: real_timeout(0.01)), self.assertRaises(CatalogError):
            await self.registry.async_activate("admin", "token")
        self.assertEqual(self.file.read_bytes(), BLUEPRINT.read_bytes())
        self.assertEqual(self.registry.source_options(), committed)

        self.stage(b"\n# replacement\n")
        self.check.side_effect = None
        original = publish

        def fail_once(*args, **kwargs):
            fail_once.calls += 1
            if fail_once.calls == 1:
                raise OSError("disk")
            return original(*args, **kwargs)

        fail_once.calls = 0
        with patch(REG + "publish", fail_once), self.assertRaises(OSError):
            await self.registry.async_activate("admin", "token")
        self.assertEqual(self.registry.source_options(), committed)
        self.assertEqual(self.registry.imported_at, committed["package_imported_at"])

    async def test_archive_retention(self):
        """Failed replacements leave no orphan, and cleanup keeps the latest valid package."""
        self.stage()
        await self.registry.async_activate("admin", "token")
        folder = self.registry.package_dir
        old = folder / f"{self.registry.package.digest}.zip"
        self.stage(b"\n# failed\n")
        self.check.side_effect = CatalogError("package_static")
        with self.assertRaises(CatalogError):
            await self.registry.async_activate("admin", "token")
        self.assertEqual(list(folder.glob("*.zip")), [old])
        self.check.side_effect = None
        self.stage(b"\n# new\n")
        await self.registry.async_activate("admin", "token")
        current = folder / f"{self.registry.package.digest}.zip"
        # User files and the current package survive the deferred cleanup.
        (folder / "other.zip").write_bytes(b"user")
        await self.registry._cleanup_packages()
        self.assertFalse(old.exists())
        self.assertTrue(current.exists())
        self.assertTrue((folder / "other.zip").exists())
        self.assertTrue((folder / "public.json").exists())

    async def test_identity_ignores_time_and_filename(self):
        """An earlier build and a renamed archive keep the content digest."""
        self.stage()
        self.registry.cancel_preview("token", "admin")
        self.assertIsNone(self.registry.imported_at)
        self.stage()
        await self.registry.async_activate("admin", "token")
        imported = self.registry.imported_at
        self.assertNotEqual(imported, self.registry.status()["built_at"])
        self.assertTrue(self.registry.source_key.endswith(self.registry.package.digest))
        self.assertTrue(self.registry.path.name.endswith(sha256(self.registry.source_key.encode()).hexdigest()[:24]))
        self.assertEqual(parse_package(fixture()).digest, self.registry.package.digest)
        self.registry.cancel_preview("token", "admin")
        self.assertEqual(self.registry.imported_at, imported)

    async def test_leaving_package_removes_public_yaml(self):
        """Returning to the bundled catalog unpublishes developer blueprint copies only."""
        from support.bundled_package import write_bundled_package

        bundled = self.root / "bundled" / "extensions.zip"
        write_bundled_package(bundled)
        with patch(REG + "bundled_archive_path", return_value=bundled):
            self.stage()
            await self.registry.async_activate("admin", "token")
            digest, imported = self.registry.package.digest, self.registry.imported_at
            self.assertTrue(self.file.is_file())
            await self.registry.async_use_bundled()
            self.assertEqual(self.registry.mode, "bundled")
            self.assertEqual(self.registry.remembered.digest, digest)
            self.assertEqual(self.registry.remembered_imported_at, imported)
            self.assertEqual(self.registry.status()["active_digest"], self.registry.package.digest)
            self.assertEqual(self.registry.status()["package_digest"], digest)
            self.assertTrue(self.file.is_file())

    async def test_reuse_republishes_the_saved_package(self):
        """Switching back uses the retained archive and its original import time."""
        with self.assertRaises(CatalogError):
            await self.registry.async_reuse("0"*64)
        self.stage()
        await self.registry.async_activate("admin", "token")
        imported, digest = self.registry.imported_at, self.registry.package.digest

        async def ready(self):
            self.catalog = SimpleNamespace(digest="remote")

        async def refreshed(self):
            return {"outcome": "updated"}

        from support.bundled_package import write_bundled_package

        bundled = self.root / "bundled" / "extensions.zip"
        write_bundled_package(bundled)
        with patch(REG + "bundled_archive_path", return_value=bundled):
            await self.registry.async_use_bundled()
        self.assertEqual(self.registry.mode, "bundled")
        with self.assertRaisesRegex(CatalogError, "package_expired"):
            await self.registry.async_reuse("0"*64)
        await self.registry.async_reuse(digest)
        self.assertTrue(self.file.is_file())
        self.assertEqual(self.registry.mode, "package")
        self.assertEqual(self.registry.package.digest, digest)
        self.assertEqual(self.registry.imported_at, imported)

    async def test_static_https_port(self):
        """The self-check uses the configured HTTPS address and its port."""
        self.stage()
        package = self.registry.preview[4]
        with patch("homeassistant.helpers.network.get_url", return_value="https://hub.internal:8443"):
            self.registry._bind_package(package)
        self.assertTrue(package.data["blueprints"][KEY]["import_url"].startswith("https://hub.internal:8443/local/"))
