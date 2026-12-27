"""Exercise native blueprint import planning and approval."""

import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from homeassistant.core import CoreState

from custom_components.sonoff_device_hub.blueprints.blueprint_ha import BlueprintHAError, native_blueprint_path
from custom_components.sonoff_device_hub.blueprints.blueprint_lifecycle import BlueprintLifecycle, LifecycleError
from custom_components.sonoff_device_hub.runtime.const import (
    DEFAULT_EXTENSIONS_OWNER,
    DEFAULT_EXTENSIONS_REF,
    DEFAULT_EXTENSIONS_REPOSITORY,
)


EXTENSION = "test_contact_link"
OWNER = "a" * 32
RAW = (
    "blueprint:\n"
    "  name: Fixture\n"
    "  description: |\n"
    "    Fixture blueprint.\n"
    "\n"
    "    version: 1.0.0\n"
    "  domain: automation\n"
    "  input: {}\n"
    "triggers: []\n"
    "actions: []\n"
)


class MemoryStore:
    """Provide deterministic HA Store reads and writes."""

    def __init__(self, *_args, **_kwargs):
        self.data = None

    async def async_load(self):
        return self.data

    async def async_save(self, payload):
        self.data = payload


class FakeHass:
    """Provide executor, task and native user lookup interfaces."""

    def __init__(self, root):
        self.config = SimpleNamespace(config_dir=root)
        self.auth = SimpleNamespace(async_get_user=self.user)
        self.allowed = True
        self.state = CoreState.running

    async def user(self, _user):
        return SimpleNamespace(is_admin=self.allowed, is_active=True)

    async def async_add_executor_job(self, target, *args):
        return await asyncio.get_running_loop().run_in_executor(None, target, *args)

    def async_create_background_task(self, coro, name):
        return asyncio.create_task(coro, name=name)


class FakeHAAdapter:
    """Inject fetch/import outcomes for the native import path."""

    def __init__(self):
        self.fail_import = False
        self.references = 0
        self.removed = False

    async def async_fetch(self, url):
        return SimpleNamespace(
            suggested_filename=f"{DEFAULT_EXTENSIONS_OWNER}/{EXTENSION}",
            raw_data=RAW,
            blueprint=SimpleNamespace(metadata={"domain": "automation", "name": "Fixture Blueprint"}),
        )

    async def async_exists(self, _path):
        return False

    async def async_references(self, _path):
        return [{}] * self.references

    def active_references(self, _path):
        return frozenset()

    async def async_validate_references(self, _path, _blueprint):
        return self.references

    async def async_verify(self, _path, *, present, active):
        del present, active

    async def async_import(self, url, *, allow_override=True, expected_path=None):
        del allow_override
        if self.fail_import:
            raise BlueprintHAError("verification_failed")
        return {
            "path": expected_path or f"{DEFAULT_EXTENSIONS_OWNER}/{EXTENSION}.yaml",
            "source_url": url,
            "exists": False,
            "overridden": False,
            "raw_data": RAW,
        }

    async def async_remove(self, _path):
        self.removed = True


class FixtureRegistry:
    """Keep a valid pinned catalog without network access."""

    def __init__(self):
        self.offline = False
        self.publish(1)

    def publish(self, marker):
        from custom_components.sonoff_device_hub.catalog.extensions_source import ExtensionsSource

        self.source = ExtensionsSource(DEFAULT_EXTENSIONS_REPOSITORY, DEFAULT_EXTENSIONS_REF)
        url = (
            f"https://github.com/{DEFAULT_EXTENSIONS_REPOSITORY}/blob/{DEFAULT_EXTENSIONS_REF}/"
            f"blueprints/automation/sonoff/{EXTENSION}.yaml"
        )
        self.catalog = SimpleNamespace(data={
            "marker": marker,
            "devices": [{"id": "test-panel", "blueprints": {EXTENSION: ["zha"]}}],
            "blueprints": {EXTENSION: {"import_url": url, "version": "1.0.0"}},
            "dashboard": [],
        })

    def status(self):
        return {
            "outcome": "error" if self.offline else "unchanged",
            "freshness": "stale" if self.offline else "fresh",
        }

    async def async_refresh(self):
        return self.status()


class NativePathTests(unittest.TestCase):
    """Map each catalog import URL to the file Home Assistant stores."""

    def test_local_source_url(self):
        """Allow only an explicit package to resolve the native HTTP folder."""
        # Re-import uses the same path across package generations.
        url = "http://127.0.0.1:18123/local/sonoff_device_hub/blueprints/demo.yaml"
        secure = "https://hub.internal:8443/local/sonoff_device_hub/blueprints/demo.yaml"
        self.assertIsNone(native_blueprint_path(url))
        self.assertIsNone(native_blueprint_path(secure))
        self.assertEqual(native_blueprint_path(url, package=True), "127.0.0.1/demo.yaml")
        self.assertEqual(native_blueprint_path(secure, package=True), "hub.internal/demo.yaml")
        self.assertEqual(native_blueprint_path(url, package=True), native_blueprint_path(url + "?v=2", package=True))
        self.assertIsNone(native_blueprint_path("http://other/demo.yaml", package=True))

    def test_catalog_urls_select_their_own_folders(self):
        stem = "test_contact_link.yaml"
        cases = {
            f"https://github.com/viys/HAmarketplace/blob/master/extensions/blueprints/automation/sonoff/{stem}":
                f"viys/{stem}",
            f"https://github.com/fork-user/extensions/blob/dev/blueprints/automation/sonoff/{stem}":
                f"fork-user/{stem}",
            f"https://raw.githubusercontent.com/other/repo/abc/extensions/blueprints/automation/sonoff/{stem}":
                f"other/{stem}",
            f"https://cdn.example.com/packs/{stem}":
                f"cdn.example.com/{stem}",
            "https://www.home-assistant.io/blueprints/tutorial.yaml":
                "homeassistant/tutorial.yaml",
        }
        for url, path in cases.items():
            with self.subTest(url=url):
                self.assertEqual(native_blueprint_path(url), path)

    def test_non_file_urls_have_no_local_path(self):
        self.assertIsNone(native_blueprint_path("https://gist.github.com/someone/abc"))
        self.assertIsNone(native_blueprint_path("https://github.com/viys/HAmarketplace"))


class LifecycleTests(unittest.IsolatedAsyncioTestCase):
    """Verify import plans, stale rejection and native remove."""

    async def asyncSetUp(self):
        self.scratch = TemporaryDirectory()
        self.addCleanup(self.scratch.cleanup)
        self.registry = FixtureRegistry()
        self.hass = FakeHass(self.scratch.name)
        with patch("custom_components.sonoff_device_hub.blueprints.blueprint_journal.Store", MemoryStore):
            self.hub = BlueprintLifecycle(self.hass, self.registry, "0.1.1")
        self.hub.ha = FakeHAAdapter()
        await self.hub.journal.async_load()

    async def test_import_plan_and_approve(self):
        plan = await self.hub.async_plan(owner=OWNER, extension_id=EXTENSION, action="install")
        self.assertEqual(plan["action"], "install")
        result = await self.hub.async_approve(owner=OWNER, plan_id=plan["plan_id"], key="1" * 32)
        self.assertEqual(result["state"], "succeeded", result)
        status = await self.hub.async_status(OWNER, EXTENSION)
        self.assertEqual(status["installed_version"], "1.0.0")
        self.assertFalse(status["remove_in_settings"])

    async def test_bundled_catalog_uses_the_local_import_folder(self):
        """A shipped package stores Blueprints under the instance host folder."""
        url = f"http://127.0.0.1:18123/local/sonoff_device_hub/blueprints/{EXTENSION}.yaml"
        self.registry.mode = "bundled"
        self.registry.package = object()
        self.registry.allow_install = True
        self.registry.catalog.data["blueprints"][EXTENSION] = {"import_url": url, "version": "1.0.0"}
        relative = f"127.0.0.1/{EXTENSION}.yaml"
        self.assertEqual(self.hub._native_path(EXTENSION), relative)
        plan = await self.hub.async_plan(owner=OWNER, extension_id=EXTENSION, action="install")
        self.assertEqual(plan["target"], relative)
        self.assertEqual(plan["source_url"], url)
        target = Path(self.scratch.name) / "blueprints" / "automation" / relative
        target.parent.mkdir(parents=True)
        target.write_text(RAW, encoding="utf-8")
        status = await self.hub.async_status(OWNER, EXTENSION)
        self.assertTrue(status["imported"])
        self.assertEqual(status["path"], relative)
        self.registry.package = None
        self.assertEqual(self.hub._native_path(EXTENSION), f"{DEFAULT_EXTENSIONS_OWNER}/{EXTENSION}.yaml")

    async def test_host_file_is_found_from_the_catalog_url(self):
        """Recognize a host-folder import, including after the configured owner changes."""
        url = f"https://cdn.example.com/packs/{EXTENSION}.yaml"
        self.registry.catalog.data["blueprints"][EXTENSION]["import_url"] = url
        from custom_components.sonoff_device_hub.catalog.extensions_source import ExtensionsSource

        self.registry.source = ExtensionsSource("fork-user/HAmarketplace", DEFAULT_EXTENSIONS_REF)
        relative = f"cdn.example.com/{EXTENSION}.yaml"
        self.assertEqual(self.hub._native_path(EXTENSION), relative)
        missed = Path(self.scratch.name) / "blueprints" / "automation" / "HAmarketplace" / f"{EXTENSION}.yaml"
        missed.parent.mkdir(parents=True)
        missed.write_text(RAW, encoding="utf-8")
        self.assertFalse((await self.hub.async_status(OWNER, EXTENSION))["imported"])
        target = Path(self.scratch.name) / "blueprints" / "automation" / relative
        target.parent.mkdir(parents=True)
        target.write_text(RAW, encoding="utf-8")
        status = await self.hub.async_status(OWNER, EXTENSION)
        self.assertTrue(status["imported"])
        self.assertEqual(status["path"], relative)
        self.assertEqual(status["installed_version"], "1.0.0")
        # A metadata correction cannot change the native installation or request an update.
        self.registry.catalog.data["devices"][0]["blueprints"][EXTENSION] = ["mqtt"]
        corrected = await self.hub.async_status(OWNER, EXTENSION)
        self.assertTrue(corrected["imported"])
        self.assertEqual(corrected["path"], relative)
        self.assertFalse(corrected["update_available"])
        self.assertEqual(target.read_text(encoding="utf-8"), RAW)

    async def test_fork_import_preserves_the_official_install_record(self):
        """Keep distinct native Blueprint ownership under official and fork owners."""
        plan = await self.hub.async_plan(owner=OWNER, extension_id=EXTENSION, action="install")
        await self.hub.async_approve(owner=OWNER, plan_id=plan["plan_id"], key="1" * 32)
        url = f"https://github.com/fork-user/extensions/blob/dev/blueprints/automation/sonoff/{EXTENSION}.yaml"
        self.registry.mode = "local"
        self.registry.allow_install = False
        self.registry.catalog.data["schema_version"] = 1
        self.registry.catalog.data["blueprints"][EXTENSION] = {"import_url": url, "version": "1.0.0"}
        with self.assertRaisesRegex(LifecycleError, "local_preview"):
            await self.hub.async_plan(owner=OWNER, extension_id=EXTENSION, action="install")
        self.registry.allow_install = True
        with patch.object(self.hub.ha, "async_import", wraps=self.hub.ha.async_import) as imported:
            plan = await self.hub.async_plan(owner=OWNER, extension_id=EXTENSION, action="install")
            self.assertEqual(plan["target"], f"fork-user/{EXTENSION}.yaml")
            await self.hub.async_approve(owner=OWNER, plan_id=plan["plan_id"], key="2" * 32)
            imported.assert_awaited_once_with(url, allow_override=False, expected_path=f"fork-user/{EXTENSION}.yaml")
        self.assertEqual(set(self.hub.journal.state["installed"]), {EXTENSION, f"fork-user/{EXTENSION}.yaml"})

    async def test_remove_requires_absence_of_references(self):
        plan = await self.hub.async_plan(owner=OWNER, extension_id=EXTENSION, action="install")
        await self.hub.async_approve(owner=OWNER, plan_id=plan["plan_id"], key="1" * 32)
        self.hub.ha.references = 1
        self.registry.offline = True
        with self.assertRaisesRegex(LifecycleError, "^blueprint_in_use$"):
            await self.hub.async_plan(owner=OWNER, extension_id=EXTENSION, action="remove")

    async def test_remove_with_stale_or_missing_catalog(self):
        """Remove a Settings import by its local path even if the catalog is unavailable."""
        relative = f"{DEFAULT_EXTENSIONS_OWNER}/{EXTENSION}.yaml"
        target = Path(self.scratch.name) / "blueprints" / "automation" / relative
        target.parent.mkdir(parents=True)
        self.registry.offline = True
        # The native adapter still receives the same path for either cache state.
        for key, catalog in (("1" * 32, self.registry.catalog), ("2" * 32, None)):
            with self.subTest(catalog_present=catalog is not None):
                self.registry.catalog = catalog
                target.write_text(RAW, encoding="utf-8")
                with patch.object(self.hub.ha, "async_remove", side_effect=lambda _path: target.unlink()) as remove:
                    plan = await self.hub.async_plan(owner=OWNER, extension_id=EXTENSION, action="remove")
                    result = await self.hub.async_approve(owner=OWNER, plan_id=plan["plan_id"], key=key)
                    self.assertEqual(result["state"], "succeeded", result)
                    remove.assert_awaited_once_with(relative)
                self.assertFalse((await self.hub.async_status(OWNER, EXTENSION))["imported"])

    async def test_remove_rechecks_references_at_approval(self):
        """Keep the Blueprint when an automation starts using it after preflight."""
        target = (
            Path(self.scratch.name) / "blueprints" / "automation" / DEFAULT_EXTENSIONS_OWNER / f"{EXTENSION}.yaml"
        )
        target.parent.mkdir(parents=True)
        target.write_text(RAW, encoding="utf-8")
        plan = await self.hub.async_plan(owner=OWNER, extension_id=EXTENSION, action="remove")
        # Simulate an automation save between preflight and approval.
        self.hub.ha.references = 1
        result = await self.hub.async_approve(owner=OWNER, plan_id=plan["plan_id"], key="1" * 32)
        self.assertEqual(result["error"], "blueprint_in_use")
        self.assertFalse(self.hub.ha.removed)

    async def test_stale_catalog_and_permissions(self):
        plan = await self.hub.async_plan(owner=OWNER, extension_id=EXTENSION, action="install")
        self.registry.offline = True
        with self.assertRaisesRegex(LifecycleError, "^stale_catalog$"):
            await self.hub.async_approve(owner=OWNER, plan_id=plan["plan_id"], key="1" * 32)
        self.registry.offline = False
        self.registry.publish(2)
        with self.assertRaisesRegex(LifecycleError, "^plan_changed$"):
            await self.hub.async_approve(owner=OWNER, plan_id=plan["plan_id"], key="1" * 32)
