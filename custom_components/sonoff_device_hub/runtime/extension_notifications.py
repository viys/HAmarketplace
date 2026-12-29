"""One instance-wide HA notification for extensions applicable to My Devices."""

from __future__ import annotations

from copy import deepcopy
import logging
import re
from typing import TYPE_CHECKING

from homeassistant.components import persistent_notification as pn
from homeassistant.core import callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.storage import Store

from ..catalog.registry_schema import semver_update_available
from ..panel.panel import PANEL_PATH
from .const import DOMAIN, NAME

if TYPE_CHECKING:
    from .runtime import Runtime

_LOGGER = logging.getLogger(__name__)
NOTIFICATION_ID = f"{DOMAIN}_extensions"
NEW_TYPES = {"blueprint", "dashboard_card"}

# Updates, new extensions, overflow text and panel link for the shared digest.
_DIGEST_TEXT = {
    "cs": ("Aktualizace", "Novinky", "Další položky: {count}", "Otevřít SONOFF Device Hub"),
    "de": ("Updates", "Neu", "{count} weitere", "SONOFF Device Hub öffnen"),
    "en": ("Updates", "New", "{count} more", "Open SONOFF Device Hub"),
    "es": ("Actualizaciones", "Novedades", "{count} más", "Abrir SONOFF Device Hub"),
    "fr": ("Mises à jour", "Nouveautés", "{count} de plus", "Ouvrir SONOFF Device Hub"),
    "id": ("Pembaruan", "Baru", "{count} lainnya", "Buka SONOFF Device Hub"),
    "it": ("Aggiornamenti", "Novità", "{count} in più", "Apri SONOFF Device Hub"),
    "ja": ("アップデート", "新着", "ほか {count} 件", "SONOFF Device Hub を開く"),
    "ko": ("업데이트", "신규", "외 {count}개", "SONOFF Device Hub 열기"),
    "nl": ("Updates", "Nieuw", "nog {count}", "SONOFF Device Hub openen"),
    "pl": ("Aktualizacje", "Nowości", "Jeszcze {count}", "Otwórz SONOFF Device Hub"),
    "pt-br": ("Atualizações", "Novidades", "Mais {count}", "Abrir o SONOFF Device Hub"),
    "ru": ("Обновления", "Новинки", "Ещё {count}", "Открыть SONOFF Device Hub"),
    "th": ("อัปเดต", "มาใหม่", "อีก {count} รายการ", "เปิด SONOFF Device Hub"),
    "tr": ("Güncellemeler", "Yenilikler", "{count} tane daha", "SONOFF Device Hub’ı aç"),
    "vi": ("Bản cập nhật", "Mới", "Còn {count} mục", "Mở SONOFF Device Hub"),
    "zh-hans": ("可更新", "新增", "另有 {count} 项", "前往 SONOFF Device Hub 查看"),
    "zh-hant": ("更新", "新增", "另有 {count} 項", "開啟 SONOFF Device Hub"),
}


def _digest_text(language: str) -> tuple[str, str, str, str]:
    """Resolve the HA instance language using the panel's locale rules."""
    value = language.lower().replace("_", "-")
    # Respect explicit scripts before region aliases, as in the panel.
    base, _, suffix = value.partition("-")
    if base == "zh":
        simplified = suffix.partition("-")[0] in {"hans", "cn", "sg", "my"}
        return _DIGEST_TEXT["zh-hans" if simplified else "zh-hant"]
    return _DIGEST_TEXT.get(value) or _DIGEST_TEXT.get(base, _DIGEST_TEXT["en"])


DEVICE_DEBOUNCE = 10
MAX_DEVICE_DELAY = 60
SAVE_RETRY_DELAY = 60
_NOTIFY_SOURCES = {"bundled", "package"}


def _empty_history() -> dict:
    """Start a source with no consumed additions or delivered versions."""
    return {}


def _history_slice(raw: dict) -> dict:
    """Keep consumed additions only after a source has completed its first check."""
    history = {}
    if isinstance(raw.get("new"), list):
        history["new"] = list(raw["new"])
    if isinstance(raw.get("updates"), dict):
        history["updates"] = dict(raw["updates"])
    return history


def _normalize_store(raw) -> dict:
    """Accept the current per-source store or migrate the old bundled history."""
    if not isinstance(raw, dict):
        return {"sources": {}}
    if isinstance(raw.get("sources"), dict):
        sources = {}
        for key, value in raw["sources"].items():
            if key in _NOTIFY_SOURCES and isinstance(value, dict):
                sources[key] = _history_slice(value)
        return {"sources": sources}
    # Earlier instances only notified for the bundled catalog.
    if "new" in raw or "updates" in raw:
        return {"sources": {"bundled": _history_slice(raw)}}
    return {"sources": {}}


def _known_additions(history: dict, store_state: dict | None, additions: set[str]) -> set[str]:
    """Skip historical additions only on the first Hub notification check."""
    if "new" in history:
        return set(history["new"])
    sources = (store_state or {}).get("sources", {})
    # A later source already has discovery additions for this catalog.
    if any(isinstance(saved, dict) and "new" in saved for saved in sources.values()):
        return set()
    return set(additions)


class ExtensionNotifications:
    """Keep delivery history separate from administrator-specific NEW badges."""

    def __init__(self, runtime: Runtime) -> None:
        """Initialize without starting work during cached catalog restoration."""
        self.runtime = runtime
        self.hass = runtime.hass
        self.store = Store(self.hass, 1, f"{DOMAIN}.extension_notifications", private=True,
                           atomic_writes=True, serialize_in_event_loop=False)
        # Only currently displayed items survive a partial install, never a dismissal.
        self.visible: dict[tuple[str, str, str, str], tuple[str, str, str]] = {}
        self.visible_by_source: dict[str, dict] = {}
        self.message: str | None = None
        self.history: dict | None = None
        self.store_state: dict | None = None
        self.source: str | None = None
        self._internal_dismiss = False
        self.unsaved = False
        self.snapshot = None
        self.task = None
        self.timer = None
        self.deadline = 0.0
        self.retry = None
        self.started = False
        self.revision = 0

    def start(self, entry) -> None:
        """Attach listeners once HA and the startup comparison are ready."""
        # Entry callbacks also remove the subscriptions during a configuration reload.
        entry.async_on_unload(pn.async_register_callback(self.hass, self._removed))
        entry.async_on_unload(self.hass.bus.async_listen(dr.EVENT_DEVICE_REGISTRY_UPDATED, self._device_changed))
        self.started = True
        if self.runtime.registry.outcome != "error":
            self.schedule()

    @callback
    def _removed(self, event, notifications) -> None:
        """Forget the displayed digest when a user dismisses it or clears all."""
        # Delivery history remains durable even when the panel is never opened.
        if event == pn.UpdateType.REMOVED and NOTIFICATION_ID in notifications:
            if self._internal_dismiss:
                self._internal_dismiss = False
                return
            self.visible.clear()
            if self.source:
                self.visible_by_source[self.source] = {}
            self.message = None

    @callback
    def _device_changed(self, event) -> None:
        """Coalesce device registry bursts without reading installed files again."""
        # Ignore cosmetic and last-seen updates in large installations.
        if not self.started:
            return
        if event.data["action"] == "create" and (device_id := event.data.get("device_id")):
            # Removals may no longer have a registry row, so always process them.
            device = dr.async_get(self.hass).async_get(device_id)
            if device and not any(domain in {"zha", "mqtt"} for domain, _ in device.identifiers):
                return
        if event.data["action"] == "update":
            changes = event.data.get("changes", {})
            if not {
                "disabled_by", "model", "model_id", "manufacturer", "config_entries",
                "identifiers", "connections", "entry_type",
            }.intersection(changes):
                # A rename changes list order without affecting notifications.
                if {"name", "name_by_user"}.intersection(changes):
                    self.runtime.inventory_revision += 1
                return
        self.runtime.inventory_revision += 1
        # A continuous stream of joins must not postpone the first scan indefinitely.
        now = self.hass.loop.time()
        if self.timer:
            self.timer.cancel()
        else:
            self.deadline = now + MAX_DEVICE_DELAY
        self.timer = self.hass.loop.call_at(min(now + DEVICE_DEBOUNCE, self.deadline), self.schedule)

    def compare(self, catalog, updates, installable, installed, failed) -> None:
        """Accept the results of one complete local comparison."""
        # Identical panel reads need no second device inventory scan.
        snapshot = (catalog, updates, installable, installed, failed)
        if not self.unsaved and self.snapshot and self.snapshot[0] is catalog and self.snapshot[1:] == snapshot[1:]:
            return
        self.snapshot = snapshot
        # A new catalog or installation result takes precedence over device debounce.
        self.schedule()

    def schedule(self) -> None:
        """Run one worker and invalidate any projection still being calculated."""
        if not self.started:
            return
        if self.timer:
            self.timer.cancel()
            self.timer = None
        # A newer snapshot will be picked up by the current worker.
        self.revision += 1
        if not self.task or self.task.done():
            self.task = self.hass.async_create_background_task(
                self._sync(), "Sonoff Device Hub extension notifications", eager_start=False,
            )

    async def _sync(self) -> None:
        """Discard stale views and isolate storage or HA failures from the panel."""
        while self.started:
            revision = self.revision
            try:
                registry = self.runtime.registry
                source = registry.mode if registry.mode in _NOTIFY_SOURCES else None
                if source is None or not registry.allow_install or not registry.catalog:
                    # Preview and a missing catalog hide the digest without a user dismiss.
                    self._stash_source()
                    self._publish({})
                elif self.snapshot and self.snapshot[0] is registry.catalog and registry.catalog:
                    if self.store_state is None:
                        self.store_state = _normalize_store(await self.store.async_load())
                    self._use_source(source)
                    view, _ = await self.runtime.async_view(unique_matches=True)
                    # Matching runs in an executor; both source and installations can change.
                    if not self.started or self.timer or self.snapshot[0] is not registry.catalog:
                        return
                    if revision != self.revision:
                        continue
                    additions = self.runtime.discovery.additions()
                    if additions is not None:
                        self._reconcile(view, additions)
            except Exception:
                _LOGGER.exception("Unable to synchronize extension notifications")
            finally:
                # A previous official write must also retry after a catalog switch.
                if self.unsaved:
                    await self._save_history()
            if revision == self.revision:
                return

    def _reconcile(self, view, additions) -> None:
        """Consume catalog additions once, including those with no local device."""
        catalog, updates, installable, installed, failed = self.snapshot
        data = catalog.data
        cards = {card["id"]: card for card in data["dashboard"]}
        models = {row["id"]: row["model"][0] for row in data["devices"]}
        additions = {key for key in additions if key.split(":")[2] in NEW_TYPES}
        # First enablement baselines old NEW badges. Later pairing cannot replay them.
        known = _known_additions(self.history, self.store_state, additions)
        delivered = dict(self.history.get("updates", {}))
        matches = {}
        for device in view.devices:
            for ext, binding in self.runtime.discovery.matches(view, device).items():
                matches.setdefault(ext, set()).add(binding)
        # Restore this source's still-visible items. On-screen tokens may belong to the previous source.
        shown = dict(self.visible_by_source.get(self.source, {})) if self.source else dict(self.visible)
        # Preserve failed checks only while the corresponding device still exists.
        visible = {
            token: row for token, row in shown.items()
            if token[1] in failed and token[1:3] in matches
            and (token[0] == "update" or token[3] in matches[token[1:3]])
        }
        for (kind, key), bindings in matches.items():
            if kind in failed:
                continue
            if kind == "blueprint":
                title = view.details[key]["name"]
                version = data["blueprints"][key]["version"]
            elif kind == "dashboard_card":
                title = cards[key]["title"]
                version = cards[key].get("version")
            else:
                title = "ZHA Quirk"
                version = data["quirks"][key]["version"]
            if (kind, key) in updates and version:
                token = ("update", kind, key, version)
                identity = f"{kind}:{key}"
                if (identity not in delivered or semver_update_available(delivered[identity], version)
                        or token in shown):
                    visible[token] = (models[min(bindings).split(":")[0]], title, version)
                    delivered[identity] = version
            elif (kind, key) in installable and kind in NEW_TYPES:
                for binding in bindings & additions:
                    token = ("new", kind, key, binding)
                    if binding not in known or token in shown:
                        visible[token] = (models[binding.split(":")[0]], title, "")
        # Unknown installation state must not consume a matched addition.
        pending = {
            binding for ext, bindings in matches.items()
            if ext[0] in failed or (ext not in installable and ext not in installed)
            for binding in bindings
        }
        history = {"new": sorted(known | (additions - pending)), "updates": delivered}
        self._publish(visible)
        if self.source:
            self.visible_by_source[self.source] = dict(self.visible)
        if history != self.history:
            # Keep deduplication effective in memory even if the disk is temporarily unavailable.
            self.history = history
            if self.source and self.store_state is not None:
                self.store_state["sources"][self.source] = history
            self.unsaved = True

    def _stash_source(self) -> None:
        """Keep the current source history and still-visible items before leaving it."""
        if not self.source:
            return
        self.visible_by_source[self.source] = dict(self.visible)
        if self.history is not None and self.store_state is not None:
            self.store_state["sources"][self.source] = self.history

    def _use_source(self, source: str) -> None:
        """Load one source's delivery history and restore items that were still showing."""
        if self.source == source:
            if self.history is None:
                saved = (self.store_state or {}).get("sources", {}).get(source)
                self.history = deepcopy(saved) if saved is not None else _empty_history()
            return
        self._stash_source()
        self.source = source
        saved = (self.store_state or {}).get("sources", {}).get(source)
        self.history = deepcopy(saved) if saved is not None else _empty_history()
        # Leave the on-screen digest in place until reconcile publishes the new source.

    async def _save_history(self) -> None:
        """Verify writes because HA Store may log a write error and return normally."""
        if self.retry:
            self.retry.cancel()
            self.retry = None
        try:
            if self.source and self.history is not None:
                if self.store_state is None:
                    self.store_state = {"sources": {}}
                self.store_state["sources"][self.source] = self.history
            payload = self.store_state if self.store_state is not None else {"sources": {}}
            await self.store.async_save(payload)
            # Read back only after a changed or previously failed write.
            self.unsaved = await self.store.async_load() != payload
        except Exception:
            _LOGGER.exception("Unable to save extension notification history")
        if self.unsaved and self.started:
            self.retry = self.hass.loop.call_later(SAVE_RETRY_DELAY, self.schedule)

    def _publish(self, visible) -> None:
        """Render one bounded digest without local names or device identifiers."""
        if visible == self.visible:
            return
        if not visible:
            # A source switch or empty digest must not count as a manual close.
            if self.message is not None or self.visible:
                self._internal_dismiss = True
                pn.async_dismiss(self.hass, NOTIFICATION_ID)
            self.message = None
        else:
            updates, new, overflow, link = _digest_text(self.hass.config.language)
            lines = []
            for group, label in (("update", updates), ("new", new)):
                # Multiple platforms and models can share one installed extension.
                rows = {token[1:3]: visible[token] for token in sorted(visible) if token[0] == group}
                if not rows:
                    continue
                lines.append(f"**{label} ({len(rows)})**")
                for model, title, version in list(rows.values())[:3]:
                    text = re.sub(r"[^\w .()+/·-]", "", f"{model} · {title} {version}")
                    lines.append(f"- {text.strip()[:120]}")
                if len(rows) > 3:
                    lines.append(f"- {overflow.format(count=len(rows) - 3)}")
                lines.append("")
            lines.append(f"[{link}](/{PANEL_PATH})")
            message = "\n".join(lines)
            # Keep current binding tokens even when HA would display identical text.
            if message != self.message:
                pn.async_create(self.hass, message, NAME, NOTIFICATION_ID)
                self.message = message
        self.visible = visible

    async def async_close(self) -> None:
        """Stop pending callbacks and remove the entry's single notification."""
        self.started = False
        if self.timer:
            self.timer.cancel()
        # Let an in-flight atomic storage write finish before reloading the entry.
        if self.task:
            await self.task
        if self.unsaved:
            await self._save_history()
        self._publish({})
