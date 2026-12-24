"""Exercise durable Quirk changes with native filesystem operations."""

import asyncio
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from custom_components.sonoff_device_hub.quirks.quirk_file import QuirkFile
from custom_components.sonoff_device_hub.quirks.quirk_ha import QuirkObservation
from custom_components.sonoff_device_hub.quirks.quirk_lifecycle import (
    GLOBAL_DEVICE_ID, QuirkLifecycle, ReviewedQuirk, ReviewedQuirkBinding, _valid_state,
)
from custom_components.sonoff_device_hub.quirks.quirk_preflight import EndpointEvidence, QuirkPreflightError, QuirkTarget

TARGET = QuirkTarget("SONOFF", "C3-FIXTURE", frozenset({1}), (
    EndpointEvidence(1, 260, 0, frozenset({0}), frozenset({25})),
))
EXTENSION = "test-sonoff.c3-inert"


class TestHost:
    """Keep state in memory and use real worker-thread filesystem calls."""

    state = None

    def __init__(self):
        """Keep each isolated test's journal independent."""
        self.persisted = None
        self.drop_next = False
        self.config_entries = Mock()
        self.config_entries.async_has_entries.return_value = True

    async def async_add_executor_job(self, target, *args):
        """Execute the synchronous preflight and file routines."""
        return await asyncio.to_thread(target, *args)

    def async_create_task(self, operation):
        """Schedule a file transition independently of the caller."""
        return asyncio.create_task(operation)

    async def async_save(self, state):
        """Simulate HA Store and an optionally failed write."""
        if self.drop_next:
            self.drop_next = False
            return
        self.persisted = deepcopy(state)

    async def async_load(self):
        """Read the confirmed durable copy."""
        return deepcopy(self.persisted)


def candidate(sequence):
    """Make a separately review-pinned and inert synthetic artifact."""
    raw = ('from zhaquirks.builder import QuirkBuilder\n'
           'QuirkBuilder("SONOFF", "C3-FIXTURE").add_to_registry()\n'
           f'FIXTURE = {sequence}\n').encode()
    digest = sha256(raw).hexdigest()
    version = f"1.0.{sequence}"
    return ReviewedQuirk(EXTENSION, version, sequence, digest, digest, len(raw), raw, TARGET)


class QuirkLifecycleTests(unittest.IsolatedAsyncioTestCase):
    """Prove approval, restart evidence, ownership and recovery boundaries."""

    async def asyncSetUp(self):
        """Set up an isolated native directory and a fresh loading state."""
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.directory = Path(work.name)
        self.host = TestHost()
        self.observation = QuirkObservation(TARGET, str(self.directory), None)
        self.manager = await self.reload()

    async def reload(self):
        """Recreate the manager using the same private store."""
        with patch("custom_components.sonoff_device_hub.quirks.quirk_lifecycle.Store", return_value=self.host):
            manager = QuirkLifecycle(self.host, lambda _: self.observation, self.directory / "built-in")
        await manager.async_load()
        return manager

    def path(self, item):
        """Look up the exact managed filename for fixture assertions."""
        return QuirkFile(self.directory, EXTENSION, item.artifact_digest, version=item.commit).path

    async def apply(self, action, item=None, *, changed=True):
        """Prepare and explicitly approve one operation as the same administrator."""
        plan = await self.manager.async_prepare("owner", "device", action, EXTENSION, item)
        reply = await self.manager.async_approve("owner", plan["plan_id"])
        self.assertEqual(reply, {"state": "idle", "restart_required": changed})
        self.assertEqual(self.manager.status(), {"state": "idle"})
        return plan["plan_id"]

    def activate(self, item):
        """Simulate the native adapter observing a newly resolved device."""
        path = str(self.path(item)) if item else None
        self.observation = replace(self.observation, selected_source=path, active_source=path)

    async def test_install_update_and_remove(self):
        """Commit managed file changes immediately and retain ownership across reload."""
        first, second = candidate(1), candidate(2)
        operation = await self.apply("install", first)
        self.assertEqual(self.path(first).read_bytes(), first.artifact)
        self.manager = await self.reload()
        binding = ReviewedQuirkBinding(self.manager, "device", second)
        self.assertEqual(self.manager.describe("owner", binding)["installed_version"], "1.0.1")
        with self.assertRaisesRegex(QuirkPreflightError, "^invalid_operation$"):
            await self.manager.async_rollback("another", operation)
        self.activate(first)
        await self.apply("update", second)
        self.assertFalse(self.path(first).exists())
        self.assertEqual(self.path(second).read_bytes(), second.artifact)
        self.activate(second)
        await self.apply("remove")
        self.assertFalse(self.path(second).exists())
        self.assertEqual(self.host.persisted, {"installed": {}, "pending": None})

    async def test_catalog_removal_checks_configured_zha_directory(self):
        """Keep the original module when ZHA points to another directory."""
        item = candidate(1)
        with patch(
            "custom_components.sonoff_device_hub.quirks.quirk_lifecycle.ensure_zha_custom_quirks_path",
            return_value=SimpleNamespace(path=str(self.directory), restart_required=False),
        ) as ensure:
            plan = await self.manager.async_prepare("owner", GLOBAL_DEVICE_ID, "install", EXTENSION, item)
            await self.manager.async_approve("owner", plan["plan_id"])
            # A saved ZHA entry still controls the directory even when disabled.
            changed = self.directory / "new_quirks"
            changed.mkdir()
            ensure.return_value.path = str(changed)
            with self.assertRaisesRegex(QuirkPreflightError, "target_changed"):
                await self.manager.async_prepare("owner", GLOBAL_DEVICE_ID, "remove", EXTENSION, None)
            self.assertEqual(self.path(item).read_bytes(), item.artifact)
            ensure.return_value.path = str(self.directory)
            plan = await self.manager.async_prepare("owner", GLOBAL_DEVICE_ID, "remove", EXTENSION, None)
            await self.manager.async_approve("owner", plan["plan_id"])
            self.assertFalse(self.path(item).exists())

    async def test_catalog_removal_after_zha_deletion(self):
        """Block a pending update after ZHA deletion but keep the managed file removable."""
        first, second = candidate(1), candidate(2)
        with patch(
            "custom_components.sonoff_device_hub.quirks.quirk_lifecycle.ensure_zha_custom_quirks_path",
            return_value=SimpleNamespace(path=str(self.directory), restart_required=False),
        ) as ensure:
            plan = await self.manager.async_prepare("owner", GLOBAL_DEVICE_ID, "install", EXTENSION, first)
            await self.manager.async_approve("owner", plan["plan_id"])
            plan = await self.manager.async_prepare("owner", GLOBAL_DEVICE_ID, "update", EXTENSION, second)
            # Simulate deleting the entry while the confirmation dialog is open.
            self.host.config_entries.async_has_entries.return_value = False
            ensure.reset_mock()
            with self.assertRaisesRegex(QuirkPreflightError, "zha_not_configured"):
                await self.manager.async_approve("owner", plan["plan_id"])
            self.assertEqual(self.path(first).read_bytes(), first.artifact)
            self.assertFalse(self.path(second).exists())
            plan = await self.manager.async_prepare("owner", GLOBAL_DEVICE_ID, "remove", EXTENSION, None)
            await self.manager.async_approve("owner", plan["plan_id"])
            self.assertFalse(self.path(first).exists())
            ensure.assert_not_called()

    async def test_catalog_approval_requires_the_exact_conflicting_script(self):
        """Review the target-only backup and reject changes to it before approval."""
        item = candidate(1)
        source = self.directory / "old.py"
        unrelated = self.directory / "other_valve.py"
        raw = item.artifact.split(b"FIXTURE =")[0]
        source.write_bytes(raw)
        unrelated.write_bytes(raw.replace(b'"C3-FIXTURE"', b'"OTHER-VALVE"'))
        with patch(
            "custom_components.sonoff_device_hub.quirks.quirk_lifecycle.ensure_zha_custom_quirks_path",
            return_value=SimpleNamespace(path=str(self.directory), restart_required=False),
        ):
            plan = await self.manager.async_prepare("owner", GLOBAL_DEVICE_ID, "install", EXTENSION, item)
            self.assertEqual(plan["backup"], {"source": "old.py", "destination": "old.back"})
            self.assertTrue(source.is_file())
            self.assertFalse(source.with_suffix(".back").exists())
            # A comment edit still matches the same model but changes the reviewed bytes.
            source.write_bytes(raw + b"# changed after review\n")
            with self.assertRaisesRegex(QuirkPreflightError, "^target_changed$"):
                await self.manager.async_approve("owner", plan["plan_id"])
            self.assertTrue(source.is_file())
            plan = await self.manager.async_prepare("owner", GLOBAL_DEVICE_ID, "install", EXTENSION, item)
            await self.manager.async_approve("owner", plan["plan_id"])
        self.assertFalse(source.exists())
        self.assertEqual(source.with_suffix(".back").read_bytes(), raw + b"# changed after review\n")
        self.assertTrue(unrelated.is_file())
        self.assertEqual(self.path(item).read_bytes(), item.artifact)

    def test_journal_accepts_arbitrary_backup_filenames(self):
        """Keep pending backup basenames that users may choose outside Python identifiers."""
        from base64 import b64encode

        raw = candidate(1).artifact
        digest = sha256(raw).hexdigest()
        after = {
            "device_id": GLOBAL_DEVICE_ID, "directory": str(self.directory), "digest": digest,
            "bytes": b64encode(raw).decode(), "fingerprint": "1" * 64, "version": "1.0.1",
        }
        pending = {
            "id": "a" * 32, "owner": "owner", "extension_id": EXTENSION, "action": "install",
            "before": None, "after": after, "state": "applying",
            "backup": {
                "source": "test-panel.py", "destination": "test-panel.back", "digest": "b" * 64,
            },
        }
        self.assertTrue(_valid_state({"installed": {}, "pending": pending}))
        # Non-canonical sonoff_hub_* names are user files and may be backed up.
        pending["backup"]["source"] = "sonoff_hub_test_panel.py"
        pending["backup"]["destination"] = "sonoff_hub_test_panel.back"
        self.assertTrue(_valid_state({"installed": {}, "pending": pending}))
        # Canonical Hub SemVer modules are never backup sources.
        pending["backup"]["source"] = "sonoff_hub_test_sonoff__c3_inert_1_0_1.py"
        pending["backup"]["destination"] = "sonoff_hub_test_sonoff__c3_inert_1_0_1.back"
        self.assertFalse(_valid_state({"installed": {}, "pending": pending}))

    async def test_failed_catalog_publish_keeps_the_custom_quirk_enabled(self):
        """Never disable a user's script when the new Hub file cannot be published."""
        item = candidate(1)
        source = self.directory / "old.py"
        raw = item.artifact.split(b"FIXTURE =")[0]
        source.write_bytes(raw)
        with (
            patch(
                "custom_components.sonoff_device_hub.quirks.quirk_lifecycle.ensure_zha_custom_quirks_path",
                return_value=SimpleNamespace(path=str(self.directory), restart_required=False),
            ),
            patch.object(QuirkFile, "publish", side_effect=QuirkPreflightError("target_unavailable")),
        ):
            plan = await self.manager.async_prepare("owner", GLOBAL_DEVICE_ID, "install", EXTENSION, item)
            with self.assertRaisesRegex(QuirkPreflightError, "^recovery_required$"):
                await self.manager.async_approve("owner", plan["plan_id"])
        self.assertEqual(source.read_bytes(), raw)
        self.assertFalse(source.with_suffix(".back").exists())

    async def test_write_ahead_journal_and_target_change(self):
        """Reject an unconfirmed journal write and observations changed since approval."""
        item = candidate(1)
        plan = await self.manager.async_prepare("owner", "device", "install", EXTENSION, item)
        self.observation = replace(self.observation, target=replace(TARGET, firmware=frozenset({2})))
        with self.assertRaisesRegex(QuirkPreflightError, "^target_changed$"):
            await self.manager.async_approve("owner", plan["plan_id"])
        self.observation = replace(self.observation, target=TARGET)
        plan = await self.manager.async_prepare("owner", "device", "install", EXTENSION, item)
        self.host.drop_next = True
        with self.assertRaisesRegex(QuirkPreflightError, "^journal_unavailable$"):
            await self.manager.async_approve("owner", plan["plan_id"])
        self.assertFalse(self.path(item).exists())

    async def test_hub_approval_is_bound_to_the_loaded_review_and_device(self):
        """A reused approval cannot escape the currently reviewed Hub binding."""
        first, second = candidate(1), candidate(2)
        plan = await self.manager.async_prepare("owner", "device", "install", EXTENSION, first)
        for device, item in (("other-device", first), ("device", second)):
            other = ReviewedQuirkBinding(self.manager, device, item)
            with self.assertRaisesRegex(QuirkPreflightError, "^invalid_plan$"):
                await self.manager.async_approve("owner", plan["plan_id"], binding=other)
        self.assertFalse(self.path(first).exists())
        accepted = ReviewedQuirkBinding(self.manager, "device", first)
        await self.manager.async_approve("owner", plan["plan_id"], binding=accepted)
        self.assertEqual(self.manager.describe("owner", accepted)["installed_version"], "1.0.1")
        with self.assertRaisesRegex(QuirkPreflightError, "^invalid_plan$"):
            await self.manager.async_approve("owner", plan["plan_id"], binding=accepted)

    async def test_installed_version_comes_from_the_filename(self):
        """Retire the module named on disk when the journal version is stale."""
        installed = candidate(1)
        await self.apply("install", installed)
        current = self.path(installed)
        renamed = current.with_name(current.name.replace("_1_0_1.py", "_1_0_0.py"))
        current.rename(renamed)
        self.host.persisted["installed"][EXTENSION]["version"] = "0.9.0"
        self.manager = await self.reload()
        same = replace(installed, commit="1.0.0")
        status = self.manager.describe("owner", ReviewedQuirkBinding(self.manager, "device", same))
        self.assertEqual(status["installed_version"], "1.0.0")
        self.assertFalse(status["update_available"])
        with self.assertRaisesRegex(QuirkPreflightError, "^no_update$"):
            await self.manager.async_prepare("owner", "device", "update", EXTENSION, same)
        self.assertEqual(renamed.read_bytes(), installed.artifact)
        self.assertEqual(self.host.persisted["installed"][EXTENSION]["version"], "0.9.0")
        newer = candidate(2)
        await self.apply("update", newer)
        self.assertFalse(renamed.exists())
        self.assertFalse(current.with_name(current.name.replace("_1_0_1.py", "_0_9_0.py")).exists())
        self.assertEqual(self.path(newer).read_bytes(), newer.artifact)
        self.assertEqual(self.host.persisted["installed"][EXTENSION]["version"], "1.0.2")

    async def test_package_identical_reinstall(self):
        """Identical package bytes should not create a pending journal or rewrite the file."""
        first = candidate(1)
        await self.apply("install", first)
        self.activate(first)
        # Ownership and approval are checked before taking the no-op path.
        with patch.object(self.manager, "_change") as write, patch.object(self.manager, "_save") as save:
            await self.apply("update", replace(first, package_digest="a"*64), changed=False)
            write.assert_not_called()
            save.assert_not_called()
        self.assertEqual(self.path(first).read_bytes(), first.artifact)

    async def test_package_reinstall(self):
        """Use a changed package to replace only the verified same-version file."""
        first = candidate(1)
        await self.apply("install", first)
        self.activate(first)
        # The version is deliberately unchanged in a developer build.
        changed = replace(candidate(2), commit=first.commit, package_digest="f"*64)
        plan = await self.manager.async_prepare(
            "owner", "device", "update", EXTENSION, changed, source_generation=1,
        )
        self.assertTrue(plan["restart_required"])
        with self.assertRaisesRegex(QuirkPreflightError, "^invalid_plan$"):
            await self.manager.async_approve("owner", plan["plan_id"], source_generation=2)
        self.assertEqual(self.path(first).read_bytes(), first.artifact)
        result = await self.manager.async_approve("owner", plan["plan_id"], source_generation=1)
        self.assertEqual(result, {"state": "idle", "restart_required": True})
        self.assertEqual(self.path(first).read_bytes(), changed.artifact)

    async def test_update_rejects_same_semver_without_bump(self):
        """Keep the installed bytes when the catalog version did not advance."""
        first = candidate(1)
        await self.apply("install", first)
        self.activate(first)
        changed = replace(candidate(2), commit="1.0.1")
        with self.assertRaisesRegex(QuirkPreflightError, "^no_update$"):
            await self.manager.async_prepare("owner", "device", "update", EXTENSION, changed)
        self.assertEqual(self.path(first).read_bytes(), first.artifact)

    async def test_interrupted_update_will_not_remove_unconfirmed_destination(self):
        """Recover after a publish collision without deleting a competing file."""
        first, second = candidate(1), candidate(2)
        await self.apply("install", first)
        self.activate(first)
        plan = await self.manager.async_prepare("owner", "device", "update", EXTENSION, second)
        original = QuirkFile.publish

        def collide(file, payload):
            """Inject a matching competitor after the preflight and journal write."""
            if file.digest == second.artifact_digest:
                file.path.write_bytes(payload)
            return original(file, payload)

        with patch.object(QuirkFile, "publish", collide), self.assertRaisesRegex(QuirkPreflightError, "^recovery_required$"):
            await self.manager.async_approve("owner", plan["plan_id"])
        self.manager = await self.reload()
        with self.assertRaisesRegex(QuirkPreflightError, "^ownership_conflict$"):
            await self.manager.async_rollback("owner", plan["plan_id"])
        self.assertEqual(self.path(second).read_bytes(), second.artifact)

    async def test_new_commit_with_equal_bytes_does_not_offer_update(self):
        """Keep the installed file when a PR commit changes only unrelated content."""
        item = candidate(1)
        await self.apply("install", item)
        self.activate(item)
        same_version = replace(item, commit="1.0.1")
        binding = ReviewedQuirkBinding(self.manager, "device", same_version)
        self.assertFalse(self.manager.describe("owner", binding)["update_available"])
        with self.assertRaisesRegex(QuirkPreflightError, "^no_update$"):
            await self.manager.async_prepare("owner", "device", "update", EXTENSION, same_version)
        self.assertEqual(self.path(item).read_bytes(), item.artifact)
