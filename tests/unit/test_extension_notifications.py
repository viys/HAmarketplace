"""Exercise instance-wide notifications with HA dispatcher, matcher and storage."""

import asyncio
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from homeassistant.components import persistent_notification as pn
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.storage import WriteError

from custom_components.sonoff_device_hub.catalog.registry_schema import validate_catalog_bundle
from custom_components.sonoff_device_hub.runtime.discovery import LocalDevice
from custom_components.sonoff_device_hub.runtime.extension_notifications import (
    ExtensionNotifications, NOTIFICATION_ID, _DIGEST_TEXT,
)
from custom_components.sonoff_device_hub.runtime.runtime import Runtime
from support.catalog_sample import sample_catalog_bytes
from support.local_import import HOST, bind_local_blueprints


class ExtensionNotificationTests(unittest.IsolatedAsyncioTestCase):
    """Use fictional devices and capture actual HA persistent notification events."""

    async def asyncSetUp(self):
        """Prepare a catalog with one unpaired release and duplicate local panels."""
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.hass = HomeAssistant(str(self.folder))
        self.hass.config.language = "en"
        self.runtime = Runtime(self.hass, "0.6.1", catalog_mode="bundled")
        self.hub = self.runtime.notifications
        self.entry = SimpleNamespace(async_on_unload=self.addCleanup)
        self.events = []
        self.addCleanup(pn.async_register_callback(self.hass, self.record))
        self.full = validate_catalog_bundle(sample_catalog_bytes())
        self.initial = deepcopy(self.full)
        # Keep the model in the catalog but remove all associations until publication.
        panel = next(row for row in self.initial["devices"] if row["id"] == "test-panel")
        panel.update(blueprints={}, dashboard=[], quirks=[])
        self.devices = [LocalDevice(str(i), "Private name", "SONOFF", "TEST-PANEL", None, "zha")
                        for i in range(2)]
        self.enterContext(patch("custom_components.sonoff_device_hub.runtime.runtime.read_inventory",
                                return_value=(self.devices, 0)))
        self.cards = [{"id": "test-panel-schedule-card", "state": "available", "installable": True}]
        self.runtime.cards.async_list = AsyncMock(return_value=self.cards)
        self.addAsyncCleanup(self.hub.async_close)

    @callback
    def record(self, action, items):
        """Observe the single Hub id without inspecting HA private data."""
        # The same callback sees manual dismissal and automatic removal.
        if NOTIFICATION_ID in items:
            self.events.append((action, items[NOTIFICATION_ID]["message"]))

    async def activate(self, data, mode="bundled"):
        """Run the production discovery and comparison path for a committed catalog."""
        registry = self.runtime.registry
        registry.mode = mode
        registry.allow_install = True
        registry.package = object()
        registry.catalog = SimpleNamespace(data=bind_local_blueprints(data), digest="test")
        await self.runtime.async_catalog_changed()
        # As in setup, finish the initial comparison before starting the worker.
        if not self.hub.started:
            self.hub.start(self.entry)
        await self.hub.task

    async def test_digest_install_and_device_removal(self):
        """Aggregate hundreds of devices, then shrink and dismiss the same digest."""
        self.devices.extend(LocalDevice(str(i), "Private name", "SONOFF", "TEST-PANEL", None, "zha")
                            for i in range(2, 202))
        await self.activate(self.initial)
        self.assertFalse(self.events)
        await self.activate(self.full)
        self.assertEqual(len(self.events), 1)
        action, message = self.events[0]
        self.assertEqual(action, pn.UpdateType.ADDED)
        self.assertIn("New (2)", message)
        self.assertIn("TEST-PANEL Weekly Schedule", message)
        self.assertIn("](/sonoff-device-hub)", message)
        self.assertNotIn("Private name", message)
        self.assertNotIn("Quirk", message)
        self.assertEqual(self.runtime.cards.async_list.await_count, 2)
        # A versionless native HA import must also count as already installed.
        path = self.folder / "blueprints" / "automation" / HOST / "test_contact_link.yaml"
        path.parent.mkdir(parents=True)
        path.write_text("blueprint:\n  name: Legacy\n", encoding="utf-8")
        await self.runtime.async_refresh_extension_updates()
        await self.hub.task
        self.assertIn("New (1)", self.events[-1][1])
        self.devices.clear()
        self.hub.schedule()
        await self.hub.task
        self.assertEqual(self.events[-1][0], pn.UpdateType.REMOVED)

    async def test_dismiss_restart_and_next_version(self):
        """Remember a dismissed update across restart and skip unrelated releases."""
        self.cards[0].update(state="installed", update_available=True)
        await self.activate(self.full)
        self.assertIn("Updates (1)", self.events[-1][1])
        self.assertNotIn("New", self.events[-1][1])
        pn.async_dismiss_all(self.hass)
        await self.activate(self.full)
        self.assertEqual(len(self.events), 2)
        # Restore only durable history, not the old in-memory visible items.
        await self.hub.async_close()
        self.hub = self.runtime.notifications = ExtensionNotifications(self.runtime)
        self.addAsyncCleanup(self.hub.async_close)
        await self.activate(self.full)
        self.assertEqual(len(self.events), 2)
        changed = deepcopy(self.full)
        next(row for row in changed["dashboard"] if row["id"] == self.cards[0]["id"])["version"] = "1.1.0"
        await self.activate(changed)
        self.assertEqual(len(self.events), 3)
        self.assertIn("1.1.0", self.events[-1][1])
        self.cards[0]["update_available"] = False
        await self.activate(changed)
        self.assertEqual(self.events[-1][0], pn.UpdateType.REMOVED)

    async def test_quirk_update_only_and_platform_filter(self):
        """Exclude new Quirks while preserving the administrator's panel badge."""
        await self.activate(self.initial)
        changed = deepcopy(self.initial)
        next(row for row in changed["devices"] if row["id"] == "test-panel")["quirks"] = ["test-panel-quirk"]
        await self.activate(changed)
        self.assertFalse(self.events)
        view, _ = await self.runtime.async_view()
        self.runtime.discovery.annotate(view, "admin")
        self.assertEqual(view.devices[0]["new_extensions"][0]["type"], "zha_quirk")
        # Exercise the real installed filename comparison for a ZHA-only extension.
        (self.folder / "sonoff_hub_test_panel_quirk_0_9_0.py").write_bytes(b"old")
        self.runtime.quirks = SimpleNamespace(installed_record=lambda key: {"directory": str(self.folder)})
        await self.activate(changed)
        self.assertIn("ZHA Quirk", self.events[-1][1])
        self.devices[:] = [LocalDevice("m", "Panel", "SONOFF", "Panel", "TEST-PANEL", "mqtt")]
        await self.activate(changed)
        self.assertEqual(self.events[-1][0], pn.UpdateType.REMOVED)

    async def test_no_replay_on_pairing_or_source_switch(self):
        """Consume unmatched additions without alerting on later device joins."""
        devices = self.devices.copy()
        self.devices.clear()
        await self.activate(self.initial)
        await self.activate(self.full)
        self.devices.extend(devices)
        await self.activate(self.full)
        self.assertFalse(self.events)
        # Local ZIP uses the same update rules as the bundled catalog.
        self.cards[0].update(state="installed", update_available=True)
        await self.activate(self.full, "package")
        self.assertIn("Updates (1)", self.events[-1][1])

    async def test_partial_failure_and_dismissed_new(self):
        """Do not clear a live card on a failed check or replay dismissed NEW."""
        await self.activate(self.initial)
        await self.activate(self.full)
        self.runtime.cards.async_list.side_effect = OSError("unavailable")
        await self.activate(self.full)
        self.assertEqual(len(self.events), 1)
        pn.async_dismiss(self.hass, NOTIFICATION_ID)
        self.runtime.cards.async_list.side_effect = None
        self.cards[0].update(state="installed", update_available=True)
        await self.activate(self.full)
        self.assertIn("Updates (1)", self.events[-1][1])
        self.assertNotIn("New", self.events[-1][1])

    async def test_stale_view_and_unload(self):
        """A stale projection may not publish after a newer comparison or unload."""
        await self.activate(self.initial)
        started, resume = asyncio.Event(), asyncio.Event()
        original = self.runtime.async_view

        async def delayed(**kwargs):
            """Hold a completed device snapshot until a second comparison arrives."""
            # This models inventory work returning late from the executor.
            result = await original(**kwargs)
            started.set()
            await resume.wait()
            return result

        with patch.object(self.runtime, "async_view", delayed):
            task = asyncio.create_task(self.activate(self.full))
            await asyncio.wait_for(started.wait(), 5)
            self.runtime.registry.catalog = SimpleNamespace(data=self.initial, digest="restored")
            await self.runtime.async_catalog_changed()
            resume.set()
            await task
        self.assertFalse(self.events)
        self.hub._device_changed(SimpleNamespace(data={"action": "create"}))
        timer = self.hub.timer
        self.hub._device_changed(SimpleNamespace(data={"action": "remove"}))
        self.assertTrue(timer.cancelled())
        await self.hub.async_close()
        self.assertTrue(self.hub.timer.cancelled())
        self.assertFalse(self.events)

    async def test_startup_baseline_skips_historical_additions(self):
        """Old panel additions stay silent after the first catalog comparison."""
        registry = self.runtime.registry
        # Simulate an existing installation whose administrator never opened My Devices.
        registry.package = object()
        registry.catalog = SimpleNamespace(data=bind_local_blueprints(self.initial), digest="initial")
        await self.runtime.async_catalog_changed()
        await self.activate(self.full)
        self.assertFalse(self.events)

    async def test_blueprint_update_and_new_card_together(self):
        """One digest combines a native Blueprint update with a newly available card."""
        await self.activate(self.initial)
        path = self.folder / "blueprints" / "automation" / HOST / "test_contact_link.yaml"
        path.parent.mkdir(parents=True)
        path.write_text("blueprint:\n  name: Panel\n  description: |\n    version: 0.8.0\n", encoding="utf-8")
        self.hass.config.language = "zh-Hans"
        await self.activate(self.full)
        self.assertEqual(len(self.events), 1)
        message = self.events[-1][1]
        self.assertIn("可更新 (1)", message)
        self.assertIn("新增 (1)", message)
        # Closing the digest does not mark the underlying NEW associations as read.
        pn.async_dismiss(self.hass, NOTIFICATION_ID)
        view, _ = await self.runtime.async_view()
        self.runtime.discovery.annotate(view, "admin")
        self.assertIn("dashboard_card", {row["type"] for row in view.devices[0]["new_extensions"]})

    async def test_traditional_chinese_notification(self):
        """Use Traditional Chinese for explicit Hant and the bare zh alias."""
        self.hass.config.language = "zh-Hant"
        await self.activate(self.initial)
        path = self.folder / "blueprints" / "automation" / HOST / "test_contact_link.yaml"
        path.parent.mkdir(parents=True)
        path.write_text("blueprint:\n  name: Panel\n  description: |\n    version: 0.8.0\n", encoding="utf-8")
        await self.activate(self.full)
        self.assertIn("**更新 (1)**", self.events[-1][1])
        self.assertIn("新增 (1)", self.events[-1][1])
        self.hass.config.language = "zh"
        self.hub.message = None
        self.hub.visible = {}
        self.hub._publish({("update", "blueprint", "door", "1.0.1"): ("TEST-PANEL", "Door", "1.0.1")})
        self.assertIn("**更新 (1)**", self.events[-1][1])

    async def test_unavailable_cards_and_external_ownership(self):
        """Exclude unavailable, externally managed and pending Dashboard resources."""
        await self.activate(self.initial)
        changed = deepcopy(self.full)
        # Only the card is new for the paired panels.
        next(row for row in changed["devices"] if row["id"] == "test-panel")["blueprints"] = {}
        self.cards[0]["installable"] = False
        await self.activate(changed)
        self.assertFalse(self.events)
        self.cards[0].update(installable=True, state="external")
        await self.activate(changed)
        self.assertFalse(self.events)

    def test_notification_languages_match_config_flow(self):
        """Require a notification translation for every shipped config flow locale."""
        # Compare locale tags case-insensitively, as in the notification resolver.
        directory = Path(__file__).resolve().parents[2] / "custom_components" / "sonoff_device_hub" / "translations"
        self.assertCountEqual(_DIGEST_TEXT.keys(), [path.stem.lower() for path in directory.glob("*.json")])

    async def test_bounded_sections(self):
        """Keep both sections bounded and deduplicated in every instance language."""
        # Distinct bindings for the same extension count once.
        rows = {(group, "blueprint", str(i), str(j)): ("TEST-PANEL", f"Title {i}", "")
                for group in ("new", "update") for i in range(5) for j in range(2)}
        for locale, updates, new, more, link in (
            ("en", "Updates", "New", "2 more", "Open SONOFF Device Hub"),
            ("de-DE", "Updates", "Neu", "2 weitere", "SONOFF Device Hub öffnen"),
            ("it", "Aggiornamenti", "Novità", "2 in più", "Apri SONOFF Device Hub"),
            ("fr-CA", "Mises à jour", "Nouveautés", "2 de plus", "Ouvrir SONOFF Device Hub"),
            ("es", "Actualizaciones", "Novedades", "2 más", "Abrir SONOFF Device Hub"),
            ("pt_BR", "Atualizações", "Novidades", "Mais 2", "Abrir o SONOFF Device Hub"),
            ("zh_CN", "可更新", "新增", "另有 2 项", "前往 SONOFF Device Hub 查看"),
            ("zh-Hans-HK", "可更新", "新增", "另有 2 项", "前往 SONOFF Device Hub 查看"),
            ("zh-TW", "更新", "新增", "另有 2 項", "開啟 SONOFF Device Hub"),
            ("cs", "Aktualizace", "Novinky", "Další položky: 2", "Otevřít SONOFF Device Hub"),
            ("id", "Pembaruan", "Baru", "2 lainnya", "Buka SONOFF Device Hub"),
            ("ja", "アップデート", "新着", "ほか 2 件", "SONOFF Device Hub を開く"),
            ("ko", "업데이트", "신규", "외 2개", "SONOFF Device Hub 열기"),
            ("nl-BE", "Updates", "Nieuw", "nog 2", "SONOFF Device Hub openen"),
            ("pl", "Aktualizacje", "Nowości", "Jeszcze 2", "Otwórz SONOFF Device Hub"),
            ("ru", "Обновления", "Новинки", "Ещё 2", "Открыть SONOFF Device Hub"),
            ("th", "อัปเดต", "มาใหม่", "อีก 2 รายการ", "เปิด SONOFF Device Hub"),
            ("tr", "Güncellemeler", "Yenilikler", "2 tane daha", "SONOFF Device Hub’ı aç"),
            ("vi", "Bản cập nhật", "Mới", "Còn 2 mục", "Mở SONOFF Device Hub"),
            ("pt-PT", "Updates", "New", "2 more", "Open SONOFF Device Hub"),
        ):
            with self.subTest(locale=locale):
                self.hass.config.language = locale
                self.hub._publish(rows)
                message = self.events[-1][1]
                self.assertEqual(message.count("Title"), 6)
                self.assertEqual(message.count(f"- {more}\n"), 2)
                self.assertLess(message.index(f"{updates} (5)"), message.index(f"{new} (5)"))
                self.assertTrue(message.endswith(f"[{link}](/sonoff-device-hub)"))
                self.hub._publish({})

    async def test_language_change_preserves_delivery_state(self):
        """Only a changed digest should use the new language, without replaying old items."""
        self.hass.config.language = "fr"
        await self.activate(self.initial)
        await self.activate(self.full)
        self.assertIn("Nouveautés (2)", self.events[-1][1])
        history = deepcopy(self.hub.history)
        # A language change alone must not republish or reset notification history.
        self.hass.config.language = "pt-BR"
        self.hub.schedule()
        await self.hub.task
        self.assertEqual(len(self.events), 1)
        self.assertEqual(self.hub.history, history)
        pn.async_dismiss(self.hass, NOTIFICATION_ID)
        self.hub.schedule()
        await self.hub.task
        self.assertEqual(len(self.events), 2)
        self.assertEqual(self.events[-1][0], pn.UpdateType.REMOVED)
        # A newly available update uses the current language without replaying additions.
        self.cards[0].update(state="installed", update_available=True)
        await self.activate(self.full)
        self.assertEqual(len(self.events), 3)
        self.assertIn("Atualizações (1)", self.events[-1][1])
        self.assertNotIn("Novidades", self.events[-1][1])

    async def test_removal_during_matching(self):
        """An inventory event invalidates an in-flight view before the debounce expires."""
        await self.activate(self.initial)
        original = self.runtime.async_view

        async def remove_after_scan(**kwargs):
            """Simulate removal immediately after scanning the registry."""
            # Returning this stale view must not cause even a brief notification.
            view = await original(**kwargs)
            self.devices.clear()
            self.hub._device_changed(SimpleNamespace(data={"action": "remove"}))
            return view

        with patch.object(self.runtime, "async_view", remove_after_scan):
            await self.activate(self.full)
        self.assertFalse(self.events)
        self.hub.schedule()
        await self.hub.task
        self.assertFalse(self.events)

    async def test_retry_failed_history_write(self):
        """Retry persistence without redisplaying a notification after dismissal."""
        await self.activate(self.initial)
        # A temporary storage error must not break a catalog comparison.
        with patch.object(self.hub.store, "async_save", AsyncMock(side_effect=OSError("full"))):
            with self.assertLogs("custom_components.sonoff_device_hub.runtime.extension_notifications", "ERROR"):
                await self.activate(self.full)
        pn.async_dismiss(self.hass, NOTIFICATION_ID)
        await self.activate(self.full)
        self.assertEqual(len(self.events), 2)
        self.assertEqual(await self.hub.store.async_load(), {"sources": {"bundled": self.hub.history}})

    async def test_storage_logged_failure_and_restart(self):
        """A swallowed HA write failure must stay dirty until a verified save."""
        await self.activate(self.initial)
        self.cards[0].update(state="installed", update_available=True)
        # Inject below Store.async_save, which catches WriteError internally.
        with patch.object(self.hub.store, "_async_write_data", AsyncMock(side_effect=WriteError("full"))):
            with self.assertLogs("homeassistant.helpers.storage", "ERROR"):
                await self.activate(self.full)
        self.assertTrue(self.hub.unsaved)
        retry = self.hub.retry
        self.assertIsNotNone(retry)
        pn.async_dismiss(self.hass, NOTIFICATION_ID)
        await self.runtime.async_refresh_extension_updates()
        await self.hub.task
        self.assertTrue(retry.cancelled())
        self.assertFalse(self.hub.unsaved)
        self.assertEqual(await self.hub.store.async_load(), {"sources": {"bundled": self.hub.history}})
        await self.hub.async_close()
        self.hub = self.runtime.notifications = ExtensionNotifications(self.runtime)
        self.addAsyncCleanup(self.hub.async_close)
        await self.activate(self.full)
        self.assertEqual([event for event, _ in self.events], [pn.UpdateType.ADDED, pn.UpdateType.REMOVED])

    async def test_shared_blueprint_keeps_same_digest(self):
        """Losing one platform must not rewrite identical notification text."""
        self.devices.append(LocalDevice("mqtt", "Panel", "SONOFF", "Panel", "TEST-PANEL", "mqtt"))
        await self.activate(self.initial)
        panel = next(row for row in self.full["devices"] if row["id"] == "test-panel")
        panel["blueprints"]["test_contact_link"] = ["zha", "mqtt"]
        await self.activate(self.full)
        self.assertEqual(len(self.hub.visible), 3)
        self.assertIn("New (2)", self.events[0][1])
        # The MQTT binding disappears but both extensions still apply to ZHA.
        self.devices.pop()
        self.hub.schedule()
        await self.hub.task
        self.assertEqual(len(self.hub.visible), 2)
        self.assertEqual(len(self.events), 1)

    async def test_history_timer_retries_without_another_refresh(self):
        """A timer retries a failed write even after switching away from official."""
        await self.activate(self.initial)
        # Capture the scheduled callback without waiting a minute for the retry.
        with patch.object(self.hass.loop, "call_later", wraps=self.hass.loop.call_later) as later:
            with patch.object(self.hub.store, "async_save", AsyncMock(return_value=None)):
                await self.activate(self.full)
        self.assertTrue(self.hub.unsaved)
        later.assert_any_call(60, self.hub.schedule)
        self.runtime.registry.mode = "package"
        self.hub.schedule()
        await self.hub.task
        self.assertIsNone(self.hub.retry)
        self.assertFalse(self.hub.unsaved)
        saved = await self.hub.store.async_load()
        self.assertEqual(saved["sources"]["bundled"], self.hub.store_state["sources"]["bundled"])

    async def test_unique_match_projection_only_for_notifications(self):
        """Only matching metadata determines the number of notification rows."""
        self.devices.extend(LocalDevice(str(i), str(i), "SONOFF", "TEST-PANEL", None, "zha")
                            for i in range(2, 1000))
        self.devices.extend([
            LocalDevice("a", "Panel", "SONOFF", "Panel", "TEST-VALVE", "mqtt"),
            LocalDevice("b", "Panel", "SONOFF", "Panel", "TEST-PANEL", "mqtt"),
        ])
        # Make both MQTT identities visible, even though they share the same model.
        panel = next(row for row in self.full["devices"] if row["id"] == "test-panel")
        panel["blueprints"]["test_contact_link"].append("mqtt")
        await self.activate(self.initial)
        with patch.object(self.runtime.discovery, "matches", wraps=self.runtime.discovery.matches) as matches:
            await self.activate(self.full)
        self.assertEqual(matches.call_count, 3)
        self.assertIsNone(self.runtime._last_counts)
        view, _ = await self.runtime.async_view()
        self.assertEqual(len(view.devices), 1002)

    async def test_device_burst_has_deadline_and_install_bypasses_it(self):
        """Bound a continuous burst and let an installation preempt its timer."""
        await self.activate(self.full)
        event = SimpleNamespace(data={"action": "create"})
        # Advance the monotonic clock without sleeping or firing real event loop timers.
        start = self.hass.loop.time()
        with patch.object(self.hass.loop, "time", return_value=start) as clock:
            for offset in range(0, 60, 5):
                clock.return_value = start + offset
                self.hub._device_changed(event)
                self.assertEqual(self.hub.timer.when(), start + min(60, offset + 10))
        timer = self.hub.timer
        self.cards[0].update(state="installed", update_available=True)
        await self.runtime.async_refresh_extension_updates()
        await self.hub.task
        self.assertTrue(timer.cancelled())
        self.assertIsNone(self.hub.timer)
        self.assertIn("Updates (1)", self.events[-1][1])

    async def test_ignore_unrelated_registry_events(self):
        """Only schedule new devices from integrations supported by the matcher."""
        await self.activate(self.full)
        device = SimpleNamespace(identifiers={("other", "id")})
        event = SimpleNamespace(data={"action": "create", "device_id": "sample"})
        # Creation includes the registry row, unlike removal.
        with patch("custom_components.sonoff_device_hub.runtime.extension_notifications.dr.async_get") as registry:
            registry.return_value.async_get.return_value = device
            self.hub._device_changed(event)
            self.assertIsNone(self.hub.timer)
            device.identifiers = {("mqtt", "id")}
            self.hub._device_changed(event)
            self.assertIsNotNone(self.hub.timer)

    async def test_new_after_recovery(self):
        """Transient Blueprint recovery and card setup defer, never consume, NEW."""
        await self.activate(self.initial)
        self.cards[0]["state"] = "yaml_pending"
        status = {"imported": False, "installed_version": None, "source_url": "test", "recovery_required": True}
        with patch.object(self.runtime.blueprints, "async_statuses", AsyncMock(return_value=dict.fromkeys(self.full["blueprints"], status))):
            await self.activate(self.full)
        self.assertFalse(self.events)
        # Recovery may finish without another catalog download.
        self.cards[0]["state"] = "available"
        self.cards[0]["installable"] = False
        await self.runtime.async_refresh_extension_updates()
        await self.hub.task
        self.assertIn("New (1)", self.events[-1][1])
        self.cards[0]["installable"] = True
        await self.runtime.async_refresh_extension_updates()
        await self.hub.task
        self.assertIn("New (2)", self.events[-1][1])
        await self.activate(self.full)
        self.assertEqual(len(self.events), 2)

    async def test_local_zip_history_is_separate_and_switch_restores_unhandled(self):
        """Notify from the active ZIP, keep source history apart, and restore unhandled items."""
        await self.activate(self.initial)
        await self.activate(self.full)
        self.assertIn("New (2)", self.events[-1][1])
        bundled_events = len(self.events)
        await self.activate(self.full, "package")
        # The same catalog is not new on Local ZIP, so the bundled NEW digest goes away.
        self.assertEqual(self.events[-1][0], pn.UpdateType.REMOVED)
        saved = await self.hub.store.async_load()
        self.assertIn("bundled", saved["sources"])
        self.assertIn("package", saved["sources"])
        await self.activate(self.full)
        self.assertEqual(len(self.events), bundled_events + 2)
        self.assertIn("New (2)", self.events[-1][1])
        pn.async_dismiss(self.hass, NOTIFICATION_ID)
        await self.activate(self.full, "package")
        await self.activate(self.full)
        last = self.events[-1]
        self.assertTrue(last[0] == pn.UpdateType.REMOVED or "New" not in last[1])

    async def test_first_local_zip_notifies_new_bindings(self):
        """A first Local ZIP with extra associations notifies those additions."""
        await self.activate(self.initial)
        await self.activate(self.full)
        self.assertIn("New (2)", self.events[-1][1])
        newer = deepcopy(self.full)
        panel = next(row for row in newer["devices"] if row["id"] == "test-panel")
        panel["blueprints"]["test_source_link"] = ["zha"]
        await self.activate(newer, "package")
        self.assertIn("New (1)", self.events[-1][1])
        self.assertNotIn("Weekly Schedule", self.events[-1][1])

    async def test_preview_does_not_publish_notifications(self):
        """A Local ZIP preview leaves the active catalog and its notifications unchanged."""
        await self.activate(self.initial)
        registry = self.runtime.registry
        registry.allow_install = False
        registry.catalog = SimpleNamespace(data=bind_local_blueprints(self.full), digest="preview")
        await self.runtime.async_catalog_changed()
        if self.hub.task:
            await self.hub.task
        self.assertFalse(self.events)
        await self.activate(self.full)
        self.assertIn("New (2)", self.events[-1][1])

    async def test_legacy_history_migrates_to_bundled(self):
        """Treat the old global delivery history as the bundled source."""
        await self.activate(self.initial)
        await self.activate(self.full)
        legacy = deepcopy(self.hub.history)
        await self.hub.async_close()
        await self.hub.store.async_save(legacy)
        self.hub = self.runtime.notifications = ExtensionNotifications(self.runtime)
        self.addAsyncCleanup(self.hub.async_close)
        await self.activate(self.full)
        self.assertEqual([event for event, _ in self.events], [pn.UpdateType.ADDED, pn.UpdateType.REMOVED])

