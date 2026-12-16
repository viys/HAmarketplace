"""Catalog-only quirk display; artifact download only on ensure/prepare."""

from __future__ import annotations

import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from custom_components.sonoff_device_hub.quirks.quirk_lifecycle import GLOBAL_DEVICE_ID, QuirkLifecycle
from custom_components.sonoff_device_hub.quirks.quirk_preflight import QuirkPreflightError
from custom_components.sonoff_device_hub.quirks.quirk_source import QuirkSourceError, fetch_published_quirk
from custom_components.sonoff_device_hub.runtime.runtime import Runtime


_QUIRK = b'from zhaquirks.const import QuirkBuilder\nQuirkBuilder("SONOFF", "TP-WGZBA")\n'
_DIGEST = "a" * 64


class QuirkBindTests(unittest.IsolatedAsyncioTestCase):
    async def test_published_quirk_requires_a_download_url(self) -> None:
        """A catalog quirk without a download URL is not fetched."""
        with patch("custom_components.sonoff_device_hub.quirks.quirk_source._fetch_raw", new_callable=AsyncMock) as fetch:
            fetch.return_value = _QUIRK
            entry = {"version": "1.0.0"}
            with self.assertRaisesRegex(QuirkSourceError, "invalid_source_path"):
                await fetch_published_quirk("tp-wgzba-quirk", entry)
            fetch.assert_not_called()

    async def test_v3_quirk_fetch_uses_the_announced_location(self) -> None:
        """Download the catalog URL verbatim."""
        url = "https://example.com/version/panel.py"
        entry = {"version": "1.0.0", "download_url": url}
        with patch("custom_components.sonoff_device_hub.quirks.quirk_source._fetch_raw", new_callable=AsyncMock) as fetch:
            fetch.return_value = _QUIRK
            self.assertEqual(await fetch_published_quirk("tp-wgzba-quirk", entry), ("tp-wgzba-quirk", _QUIRK))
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
                {"id": "tp-wgzba", "model": "TP-WGZBA", "manufacturer": "SONOFF",
                 "quirks": ["tp-wgzba-quirk"]},
                {"id": "trv-zbl", "model": "TRV-ZBL", "manufacturer": "SONOFF",
                 "quirks": ["trv-zbl-quirk"]},
            ],
            "quirks": {
                "tp-wgzba-quirk": {
                    "version": "1.0.0",
                    "download_url": "https://example.com/quirks/tp-wgzba-quirk/1.0.0/quirk.py",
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
            status = await runtime.async_quirk_display_status("tp-wgzba-quirk")
        fetch.assert_not_called()
        self.assertIsNotNone(status)
        assert status is not None
        self.assertEqual(status["extension_id"], "tp-wgzba-quirk")
        self.assertEqual(status["available_version"], "1.0.0")
        self.assertIsNone(status["installed_version"])
        self.assertEqual(status["device_model"], "TP-WGZBA")
        self.assertEqual(status["device_id"], GLOBAL_DEVICE_ID)
        self.assertFalse(status["update_available"])

    async def test_display_status_includes_journal_install(self) -> None:
        runtime = self._runtime()
        runtime.quirks.installed_record = MagicMock(return_value={
            "version": "1.0.0", "digest": _DIGEST,
            "device_id": GLOBAL_DEVICE_ID, "directory": "/tmp", "bytes": "", "fingerprint": "f" * 64,
        })
        status = await runtime.async_quirk_display_status("tp-wgzba-quirk", device_id="dev-1")
        assert status is not None
        self.assertEqual(status["installed_version"], "1.0.0")
        self.assertEqual(status["device_id"], "dev-1")

    async def test_ensure_binding_fetches_one_quirk(self) -> None:
        runtime = self._runtime()

        async def fake_fetch(extension_id: str, entry: dict, *, official: bool = False):
            self.assertEqual(extension_id, "tp-wgzba-quirk")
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
            binding = await runtime.async_ensure_quirk_binding("tp-wgzba-quirk")

        self.assertEqual(binding.candidate.extension_id, "tp-wgzba-quirk")
        self.assertEqual(binding.device_id, GLOBAL_DEVICE_ID)
        self.assertIs(runtime.binding_for(extension_id="tp-wgzba-quirk"), binding)
        self.assertIsNone(runtime.binding_for(extension_id="trv-zbl-quirk"))

    async def test_ensure_binding_missing_catalog_raises(self) -> None:
        runtime = self._runtime()
        with self.assertRaises(QuirkPreflightError):
            await runtime.async_ensure_quirk_binding("missing-quirk")


if __name__ == "__main__":
    unittest.main()
