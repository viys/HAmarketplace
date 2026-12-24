"""Catalog-only quirk display; artifact download only on ensure/prepare."""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from custom_components.sonoff_device_hub.panel.websocket import _quirk
from custom_components.sonoff_device_hub.quirks.quirk_file import installed_quirk_versions
from custom_components.sonoff_device_hub.quirks.quirk_lifecycle import GLOBAL_DEVICE_ID, QuirkLifecycle
from custom_components.sonoff_device_hub.quirks.quirk_preflight import QuirkPreflightError
from custom_components.sonoff_device_hub.quirks.quirk_source import QuirkSourceError, fetch_published_quirk
from custom_components.sonoff_device_hub.runtime.discovery import LocalDevice, build_view
from custom_components.sonoff_device_hub.runtime.runtime import Runtime
from custom_components.sonoff_device_hub.catalog.registry_schema import validate_catalog_bundle
from support.catalog_sample import sample_catalog_bytes


_QUIRK = b'from zhaquirks.const import QuirkBuilder\nQuirkBuilder("SONOFF", "TEST-PANEL")\n'


class QuirkBindTests(unittest.IsolatedAsyncioTestCase):
    async def test_missing_zha_blocks_writes_before_download(self) -> None:
        """Require a saved ZHA entry even when the catalog exposes a Quirk."""
        runtime = self._runtime()
        entries = runtime.hass.config_entries.async_has_entries
        entries.return_value = False
        # Both actions must stop before fetching an artifact or preparing a directory.
        with patch.object(runtime, "async_ensure_quirk_binding", AsyncMock()) as fetch:
            for action in ("install", "update"):
                with self.assertRaisesRegex(QuirkPreflightError, "zha_not_configured"):
                    await _quirk(runtime, "admin", "prepare_quirk", {
                        "extension_id": "test-panel-quirk", "action": action,
                    })
            entries.assert_called_with("zha", include_ignore=False, include_disabled=True)
            fetch.assert_not_awaited()

    async def test_restart_hint_belongs_only_to_the_approval_response(self) -> None:
        """Report the committed result for both approval paths without changing later reads."""
        runtime = self._runtime()
        scope = {"extension_id": "test-panel-quirk"}
        binding = MagicMock(lifecycle=runtime.quirks)
        binding.candidate.extension_id = scope["extension_id"]
        runtime.quirks.describe.return_value = scope
        runtime.quirks.async_auto_verify.return_value = scope
        with (
            patch.object(runtime, "async_init_quirks", AsyncMock()),
            patch.object(runtime, "async_quirk_display_status", AsyncMock(return_value=scope)),
            patch.object(runtime, "async_ensure_quirk_binding", AsyncMock(return_value=binding)),
            patch.object(runtime, "binding_for", return_value=binding),
        ):
            for catalog_file in ("", None):
                runtime.registry.catalog_file = catalog_file
                for changed in (False, True):
                    runtime.quirks.async_approve.return_value = {"state": "idle", "restart_required": changed}
                    result = await _quirk(runtime, "admin", "approve_quirk", {**scope, "plan_id": "b"*32})
                    self.assertEqual(result, {"quirk": scope, "restart_required": changed})
                    self.assertEqual(await _quirk(runtime, "admin", "get_quirk", scope), {"quirk": scope})

    async def test_mqtt_device_cannot_select_a_model_quirk(self) -> None:
        """Device requests require a compatible Quirk even with an explicit catalog ID."""
        data = validate_catalog_bundle(sample_catalog_bytes())
        inventory = [LocalDevice("valve", "Valve", "SONOFF", "Valve", "TEST-VALVE", "mqtt")]
        view = build_view((inventory, 0), data, "0.4.8")
        runtime = self._runtime()
        with patch.object(runtime, "async_view", AsyncMock(return_value=(view, None))):
            for scope in ({"device_id": "valve"}, {"device_id": "valve", "extension_id": "test-valve-quirk"}):
                self.assertEqual(await _quirk(runtime, "admin", "get_quirk", scope), {"quirk": None})
                with self.assertRaisesRegex(QuirkPreflightError, "quirk_unavailable"):
                    await _quirk(runtime, "admin", "prepare_quirk", {**scope, "action": "install"})

    async def test_published_quirk_requires_a_download_url(self) -> None:
        """A catalog quirk without a download URL is not fetched."""
        with patch("custom_components.sonoff_device_hub.quirks.quirk_source._fetch_raw", new_callable=AsyncMock) as fetch:
            fetch.return_value = _QUIRK
            entry = {"version": "1.0.0"}
            with self.assertRaisesRegex(QuirkSourceError, "invalid_source_path"):
                await fetch_published_quirk("test-panel-quirk", entry)
            fetch.assert_not_called()

    async def test_v3_quirk_fetch_uses_the_announced_location(self) -> None:
        """Download the catalog URL verbatim."""
        url = "https://example.com/version/panel.py"
        entry = {"version": "1.0.0", "download_url": url}
        with patch("custom_components.sonoff_device_hub.quirks.quirk_source._fetch_raw", new_callable=AsyncMock) as fetch:
            fetch.return_value = _QUIRK
            self.assertEqual(await fetch_published_quirk("test-panel-quirk", entry), ("test-panel-quirk", _QUIRK))
            self.assertEqual(fetch.await_args.args, (url,))

    def _runtime(self) -> Runtime:
        hass = MagicMock()
        hass.config.path = MagicMock(side_effect=lambda *parts: str(Path("/tmp") / Path(*parts)))
        runtime = Runtime(hass, "0.0-test")
        runtime.quirks = MagicMock(spec=QuirkLifecycle)
        runtime.quirks.async_settle_after_restart = AsyncMock(return_value=False)
        runtime.quirks.installed_record = MagicMock(return_value=None)
        runtime.registry.catalog = MagicMock()
        runtime.registry.catalog.data = {
            "devices": [
                {"id": "test-panel", "model": ["TEST-PANEL"], "manufacturer": "SONOFF",
                 "quirks": ["test-panel-quirk"]},
                {"id": "test-valve", "model": ["TEST-VALVE"], "manufacturer": "SONOFF",
                 "quirks": ["test-valve-quirk"]},
            ],
            "quirks": {
                "test-panel-quirk": {
                    "version": "1.0.0",
                    "download_url": "https://example.com/quirks/test-panel-quirk/1.0.0/quirk.py",
                },
            },
        }
        return runtime

    async def test_display_status_from_catalog_without_fetch(self) -> None:
        runtime = self._runtime()
        with patch(
            "custom_components.sonoff_device_hub.runtime.runtime.fetch_published_quirk",
            new_callable=AsyncMock,
        ) as fetch:
            status = await runtime.async_quirk_display_status("test-panel-quirk")
        fetch.assert_not_called()
        self.assertIsNotNone(status)
        assert status is not None
        self.assertEqual(status["extension_id"], "test-panel-quirk")
        self.assertEqual(status["available_version"], "1.0.0")
        self.assertIsNone(status["installed_version"])
        self.assertEqual(status["device_model"], "TEST-PANEL")
        self.assertEqual(status["device_id"], GLOBAL_DEVICE_ID)
        self.assertFalse(status["update_available"])

    async def test_display_status_reads_the_installed_filename(self) -> None:
        """Show the highest filename SemVer when an older module is still on disk."""
        runtime = self._runtime()
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        directory = Path(work.name)
        payload = b"installed-quirk\n"
        (directory / "sonoff_hub_test_panel_quirk_1_0_0.py").write_bytes(payload)
        older = b"older\n"
        (directory / "sonoff_hub_test_panel_quirk_0_9_0.py").write_bytes(older)
        runtime.quirks.installed_record = MagicMock(return_value={
            "version": "0.9.0", "digest": sha256(older).hexdigest(),
            "device_id": GLOBAL_DEVICE_ID, "directory": str(directory), "bytes": "", "fingerprint": "f" * 64,
        })

        async def _executor(target, *args):
            return target(*args)

        runtime.hass.async_add_executor_job = _executor
        with patch.object(Path, "read_bytes", side_effect=AssertionError("script read")):
            status = await runtime.async_quirk_display_status("test-panel-quirk", device_id="dev-1")
        assert status is not None
        self.assertEqual(status["installed_version"], "1.0.0")
        self.assertFalse(status["update_available"])
        self.assertEqual(status["device_id"], "dev-1")

    def test_one_listing_names_every_installed_quirk(self) -> None:
        """Read versions from one directory listing and leave single modules unread."""
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        directory = Path(work.name)
        (directory / "sonoff_hub_test_panel_quirk_1_0_0.py").write_bytes(b"panel\n")
        (directory / "sonoff_hub_test_valve_quirk_0_9_0.py").write_bytes(b"valve\n")
        (directory / "sonoff_hub_test_sonoff__c3_inert_1_2_3.py").write_bytes(b"namespaced\n")
        records = [
            ("test-panel-quirk", str(directory)),
            ("test-valve-quirk", str(directory)),
            ("test-sonoff.c3-inert", str(directory)),
        ]
        original = Path.iterdir
        listings = 0
        target = directory.resolve()

        def counting(path: Path):
            nonlocal listings
            try:
                same = path.resolve() == target
            except OSError:
                same = False
            if same:
                listings += 1
            return original(path)

        with patch.object(Path, "read_bytes", side_effect=AssertionError("script read")), patch.object(Path, "iterdir", counting):
            found = installed_quirk_versions(records)
        self.assertEqual(listings, 1)
        self.assertEqual(found, {
            "test-panel-quirk": "1.0.0",
            "test-valve-quirk": "0.9.0",
            "test-sonoff.c3-inert": "1.2.3",
        })

    def test_several_modules_use_the_highest_filename(self) -> None:
        """Keep the highest SemVer when older modules remain, without reading them."""
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        directory = Path(work.name)
        (directory / "sonoff_hub_test_panel_quirk_1_9_0.py").write_bytes(b"nine\n")
        (directory / "sonoff_hub_test_panel_quirk_1_10_0.py").write_bytes(b"ten\n")
        (directory / "sonoff_hub_test_panel_quirk_0_9_0.py").write_bytes(b"old\n")
        with patch.object(Path, "read_bytes", side_effect=AssertionError("script read")):
            found = installed_quirk_versions([("test-panel-quirk", str(directory))])
        self.assertEqual(found, {"test-panel-quirk": "1.10.0"})

    async def test_ensure_binding_fetches_one_quirk(self) -> None:
        runtime = self._runtime()

        async def fake_fetch(extension_id: str, entry: dict, *, official: bool = False, allow_fake_ip: bool = False):
            """Observe source-specific DNS flags without network traffic."""
            # This fixture has no explicit proxy approval.
            self.assertFalse(allow_fake_ip)
            self.assertEqual(extension_id, "test-panel-quirk")
            self.assertTrue(entry["download_url"].endswith("/quirk.py"))
            self.assertFalse(official)
            return extension_id, _QUIRK

        with (
            patch(
                "custom_components.sonoff_device_hub.runtime.runtime.fetch_published_quirk",
                side_effect=fake_fetch,
            ),
            patch.object(runtime, "async_init_quirks", AsyncMock()),
        ):
            binding = await runtime.async_ensure_quirk_binding("test-panel-quirk")

        self.assertEqual(binding.candidate.extension_id, "test-panel-quirk")
        self.assertEqual(binding.device_id, GLOBAL_DEVICE_ID)
        self.assertIs(runtime.binding_for(extension_id="test-panel-quirk"), binding)
        self.assertIsNone(runtime.binding_for(extension_id="test-valve-quirk"))

    async def test_ensure_binding_missing_catalog_raises(self) -> None:
        runtime = self._runtime()
        with self.assertRaises(QuirkPreflightError):
            await runtime.async_ensure_quirk_binding("missing-quirk")


if __name__ == "__main__":
    unittest.main()
