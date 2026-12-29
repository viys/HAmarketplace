"""Entry-owned C1 state shared by the panel API and diagnostic providers."""

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
import json
import logging
from pathlib import Path
from secrets import token_bytes
from time import monotonic
from urllib.parse import urlsplit

from homeassistant.const import __version__ as HA_VERSION
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from ..blueprints.blueprint_journal import JournalError
from ..blueprints.blueprint_lifecycle import BlueprintLifecycle
from ..cards.card_asset import CardError
from .const import DOMAIN
from ..cards.dashboard_cards import DashboardCards
from .discovery import (
    DiscoveryView, build_supported_devices, build_view, catalog_device_detail, read_inventory,
)
from .events import EventLog
from .extension_discovery import ExtensionDiscovery
from .extension_notifications import ExtensionNotifications
from ..quirks.quirk_ha import observe_quirk
from ..quirks.quirk_file import installed_quirk_version, installed_quirk_versions
from ..quirks.quirk_lifecycle import GLOBAL_DEVICE_ID, QuirkLifecycle, ReviewedQuirk, ReviewedQuirkBinding
from ..quirks.quirk_preflight import QuirkPreflightError, catalog_quirk_target
from ..quirks.quirk_source import (
    QuirkSourceError, fetch_published_quirk, quirk_dirs_in_catalog, quirk_extension_id,
)
from ..catalog.registry_schema import catalog_quirk_version, semver_update_available
from ..catalog.registry import Registry
from ..catalog.device_images import DeviceImages, image_id

API_VERSION = 1
CAPABILITIES = ["status", "catalog", "discovery", "diagnostics"]
DIAGNOSTIC_BYTES = 256 * 1024
_LOGGER = logging.getLogger(__name__)


async def _async_installed_filename_version(hass: HomeAssistant, extension_id: str, record: dict | None) -> str | None:
    """Read one installed Quirk SemVer from its module filename."""
    if not isinstance(record, dict) or not isinstance(record.get("directory"), str):
        return None
    return await hass.async_add_executor_job(
        installed_quirk_version, Path(record["directory"]), extension_id,
    )


@dataclass(slots=True)
class OverviewSnapshot:
    """Hold only projected rows for a single unfinished administrator request."""

    items: list[dict]
    inventory: str
    catalog: str | None
    nonce: str
    expiry: asyncio.TimerHandle | None = None


class Runtime:
    """Own catalog, local inventory projections and sanitized diagnostics."""

    def __init__(
        self, hass: HomeAssistant, version: str,
        *, catalog_mode: str | None = None, catalog_install: bool = False,
    ) -> None:
        """Create an entry's private cache path and process-local state."""
        self.hass = hass
        self.version = version
        self.events = EventLog()
        self.registry = Registry(
            hass,
            Path(hass.config.path(".storage", f"{DOMAIN}.catalog")),
            self.events,
            mode=catalog_mode or "bundled", allow_install=catalog_install,
        )
        self.images = DeviceImages(self.registry)
        self.blueprints = BlueprintLifecycle(hass, self.registry, version)
        self.cards = DashboardCards(hass)
        self.quirks: QuirkLifecycle | None = None
        self.reviewed_quirks: dict[str, ReviewedQuirkBinding] = {}
        self.cursor_key = token_bytes(32)
        self.overview_pages: dict[tuple[str, str], OverviewSnapshot] = {}
        self.inventory_revision = 0
        self.update_revision = 0
        self._extension_updates: set[tuple[str, str]] = set()
        self.discovery = ExtensionDiscovery(self.registry)
        self.notifications = ExtensionNotifications(self)
        self._comparison_lock = asyncio.Lock()
        self.registry.after_catalog = self.async_catalog_changed
        self._last_counts = None
        self._last_count_event = float("-inf")

    @property
    def reviewed_quirk(self) -> ReviewedQuirkBinding | None:
        """Compatibility: sole bound quirk when exactly one extension is attached."""
        if len(self.reviewed_quirks) == 1:
            return next(iter(self.reviewed_quirks.values()))
        return None

    def attach_reviewed_quirk(self, binding: ReviewedQuirkBinding, *, replace: bool = False) -> None:
        """Expose a reviewed local artifact keyed by extension id."""
        key = binding.candidate.extension_id
        if key in self.reviewed_quirks and not replace:
            raise ValueError("quirk_conflict")
        self.reviewed_quirks[key] = binding

    def binding_for(
        self, device_id: str | None = None, *, extension_id: str | None = None,
    ) -> ReviewedQuirkBinding | None:
        """Resolve by extension id, or the sole binding when neither key is set."""
        if extension_id is not None:
            return self.reviewed_quirks.get(extension_id)
        if device_id is not None:
            # Device pages resolve extension_id in the websocket layer first.
            return None
        return self.reviewed_quirk

    async def async_init_quirks(self) -> None:
        """Load the quirk journal once when ZHA custom quirks are available."""
        if self.quirks is not None:
            return
        try:
            import zhaquirks
            package_root = Path(next(iter(zhaquirks.__path__))).resolve()
        except (ImportError, StopIteration, OSError, RuntimeError):
            self.events.record("quirk_failure", error="zha_not_ready")
            return
        lifecycle = QuirkLifecycle(
            self.hass, lambda device_id: observe_quirk(self.hass, device_id), package_root,
        )
        try:
            await lifecycle.async_load()
        except QuirkPreflightError as error:
            code = str(error) or "journal_unavailable"
            self.events.record("quirk_failure", error=code)
            return
        self.quirks = lifecycle

    def quirk_dir_for(self, extension_id: str) -> str | None:
        """Map a model-global extension id to its catalog quirks/<dir> path."""
        current = self.registry.catalog
        if current is None:
            return None
        for quirk_dir in quirk_dirs_in_catalog(current.data):
            try:
                if quirk_extension_id(quirk_dir) == extension_id:
                    return quirk_dir
            except QuirkSourceError:
                continue
        return None

    def quirk_model_for(self, extension_id: str) -> str | None:
        """Manufacturer model string for a catalog quirk id, when listed."""
        current = self.registry.catalog
        if current is None:
            return None
        for device in current.data.get("devices", []):
            for quirk_dir in device.get("quirks") or []:
                try:
                    if quirk_extension_id(quirk_dir) == extension_id:
                        model = device.get("model")
                        return " / ".join(model) if model else None
                except QuirkSourceError:
                    continue
        return None

    async def async_ensure_quirk_binding(self, extension_id: str) -> ReviewedQuirkBinding:
        """Download one catalog quirk.py and bind it for prepare/approve."""
        if not self.registry.allow_install:
            raise QuirkPreflightError("local_preview")
        await self.async_init_quirks()
        if self.quirks is None:
            raise QuirkPreflightError("quirk_unavailable")
        current = self.registry.catalog
        catalog_data = current.data if current else None
        entry = (catalog_data or {}).get("quirks", {}).get(extension_id)
        artifact_version = catalog_quirk_version(catalog_data, extension_id)
        existing = self.reviewed_quirks.get(extension_id)
        if existing is not None and (
            entry and self.registry.package is None and not existing.candidate.package_digest
            and existing.candidate.commit == artifact_version
        ):
            return existing
        if self.quirk_dir_for(extension_id) is None or artifact_version is None or not isinstance(entry, dict):
            raise QuirkPreflightError("quirk_unavailable")
        try:
            package = self.registry.package
            if package:
                bound_id, artifact = extension_id, package.read(entry["download_url"])
            else:
                bound_id, artifact = await fetch_published_quirk(
                    extension_id, entry, official=self.registry.mode == "official", allow_fake_ip=self.registry.allow_fake_ip,
                )
            if self.registry.catalog is not current:
                raise QuirkPreflightError("target_changed")
            digest = sha256(artifact).hexdigest()
            expected = {
                (rule["predicates"]["manufacturer"], rule["predicates"]["model"])
                for device in catalog_data["devices"] if extension_id in device.get("quirks", [])
                for rule in device.get("match_rules", []) if rule["integration"] == "zha"
            }
            target = catalog_quirk_target(artifact, expected or None)
        except (QuirkSourceError, QuirkPreflightError) as error:
            code = str(error) or "artifact_unavailable"
            self.events.record("quirk_failure", error=code)
            raise QuirkPreflightError(code) from error
        if bound_id != extension_id:
            raise QuirkPreflightError("quirk_unavailable")
        candidate = ReviewedQuirk(
            extension_id, artifact_version, 1, digest, digest, len(artifact), artifact, target,
            package_digest=package.digest if package else None,
        )
        binding = ReviewedQuirkBinding(self.quirks, GLOBAL_DEVICE_ID, candidate)
        self.attach_reviewed_quirk(binding, replace=True)
        self.events.record("quirk_bound")
        if await self.quirks.async_settle_after_restart():
            self.events.record("quirk_transition")
        _LOGGER.debug("bound reviewed quirk %s on demand (model-global)", extension_id)
        return binding

    async def async_quirk_display_status(
        self, extension_id: str, *, owner: str = "", device_id: str | None = None, device_model: str | None = None,
    ) -> dict | None:
        """Status for the panel. The installed version is read from the local module filename."""
        await self.async_init_quirks()
        in_catalog = self.quirk_dir_for(extension_id) is not None
        installed = self.quirks.installed_record(extension_id) if self.quirks is not None else None
        if not in_catalog and installed is None:
            return None
        model = device_model or self.quirk_model_for(extension_id) or extension_id
        catalog_data = self.registry.catalog.data if self.registry.catalog else None
        available = catalog_quirk_version(catalog_data, extension_id)
        installed_version = await _async_installed_filename_version(self.hass, extension_id, installed)
        operation = self.quirks.operation_status(owner, extension_id) if self.quirks is not None else {
            "state": "idle", "operation_id": None, "pending_action": None,
        }
        return {
            "extension_id": extension_id,
            "available_version": available,
            "installed_version": installed_version,
            "legacy_installed": False,
            "update_available": semver_update_available(installed_version, available),
            **operation,
            "device_id": device_id or GLOBAL_DEVICE_ID,
            "device_model": model,
        }

    async def _async_extension_updates(
        self, catalog: dict,
    ) -> tuple[set[tuple[str, str]], set[tuple[str, str]], set[tuple[str, str]], set[str]]:
        """Compare each curated extension once, using local state and one catalog snapshot."""
        updates = set()
        installable = set()
        installed = set()
        failed = set()
        try:
            blueprints = catalog.get("blueprints", {})
            statuses = await self.blueprints.async_statuses(list(blueprints))
            for extension_id, item in blueprints.items():
                # Status also reads native HA imports that are absent from the Hub journal.
                status = statuses[extension_id]
                if status["imported"]:
                    installed.add(("blueprint", extension_id))
                elif status["source_url"] and not status["recovery_required"]:
                    installable.add(("blueprint", extension_id))
                if semver_update_available(status["installed_version"], item["version"]):
                    updates.add(("blueprint", extension_id))
        except JournalError:
            failed.add("blueprint")
        if self.quirks is not None:
            try:
                quirks = catalog.get("quirks", {})
                records: list[tuple[str, str]] = []
                for extension_id in quirks:
                    record = self.quirks.installed_record(extension_id)
                    if isinstance(record, dict) and isinstance(record.get("directory"), str):
                        records.append((extension_id, record["directory"]))
                versions = (
                    await self.hass.async_add_executor_job(installed_quirk_versions, records) if records else {}
                )
                for extension_id, item in quirks.items():
                    if semver_update_available(versions.get(extension_id), item["version"]):
                        updates.add(("zha_quirk", extension_id))
            except QuirkPreflightError:
                failed.add("zha_quirk")
        else:
            failed.add("zha_quirk")
        cards = [card for card in catalog.get("dashboard", []) if "version" in card]
        if cards:
            try:
                statuses = await self.cards.async_list(cards)
            except (CardError, HomeAssistantError, OSError):
                failed.add("dashboard_card")
                statuses = []
            installable.update(
                ("dashboard_card", row["id"]) for row in statuses
                if row["state"] == "available" and row["installable"]
            )
            # Pending or conflicted cards may become installable after recovery.
            installed.update(
                ("dashboard_card", row["id"]) for row in statuses
                if row["state"] in {"installed", "external"}
            )
            updates.update(
                ("dashboard_card", row["id"]) for row in statuses
                if row["state"] == "installed" and row["update_available"]
            )
        return updates, installable, installed, failed

    def clear_overview_pages(self) -> None:
        """Drop unfinished overview snapshots and cancel their idle timers."""
        snapshots = list(self.overview_pages.values())
        self.overview_pages.clear()
        for snapshot in snapshots:
            if snapshot.expiry is not None:
                snapshot.expiry.cancel()
                snapshot.expiry = None

    async def async_catalog_changed(self) -> None:
        """Compare catalog bindings only on activation, separate from installed file checks."""
        # A different source can change the lists without changing any update badges.
        self.update_revision += 1
        self.clear_overview_pages()
        await self.discovery.async_catalog_changed()
        await self.async_refresh_extension_updates()

    async def async_refresh_extension_updates(self) -> None:
        """Compare installed extensions with the catalog Hub is using."""
        try:
            # A panel comparison must not overwrite a later installation result.
            async with self._comparison_lock:
                current = self.registry.catalog
                updates, installable, installed, failed = (
                    await self._async_extension_updates(current.data) if current else (set(), set(), set(), set())
                )
                if current is self.registry.catalog:
                    if self._extension_updates != updates:
                        self.update_revision += 1
                    self._extension_updates = updates
                    self.notifications.compare(current, updates, installable, installed, failed)
        except Exception:
            _LOGGER.exception("Extension update comparison failed")

    async def async_view(
        self, *, include_updates: bool = False, unique_matches: bool = False, overview: bool = False,
    ) -> tuple[DiscoveryView, str | None]:
        """Read HA locally and compute matching from one captured catalog."""
        current = self.registry.catalog
        data = current.data if current else None
        inventory = read_inventory(self.hass, sort_devices=not unique_matches)
        updates = self._extension_updates if include_updates else None
        view = await self.hass.async_add_executor_job(
            lambda: build_view(
                inventory, data, self.version, updates, unique_matches=unique_matches, overview=overview,
            ),
        )
        if view.supported is not None and data:
            _attach_images(view.supported, data, self.registry.source_key)
        now = monotonic()
        if not unique_matches and view.counts != self._last_counts and now - self._last_count_event >= 10:
            self._last_counts = view.counts
            self._last_count_event = now
            # Only safe aggregate values reach the ring and HA logger.
            self.events.record("match_counts", counts={**view.counts, **view.counts["reason_counts"]})
        return view, current.digest if current else None

    async def async_supported_devices(self) -> list[dict]:
        """List every resolved catalog device with optional in-home match overlay."""
        current = self.registry.catalog
        data = current.data if current else None
        inventory = read_inventory(self.hass)
        source = self.registry.source_key
        rows = await self.hass.async_add_executor_job(
            build_supported_devices, inventory, data, self._extension_updates,
        )
        if data:
            _attach_images(rows, data, source)
        return rows

    async def async_catalog_device(self, catalog_device_id: str) -> dict | None:
        """Return model-scoped extension bundles for Supported detail."""
        current = self.registry.catalog
        data = current.data if current else None
        return catalog_device_detail(data, catalog_device_id)

    async def async_card_catalog(self, device_id: str | None) -> list[dict]:
        """Resolve card bindings from the active packaged catalog."""
        while True:
            current = self.registry.catalog
            if current is None:
                return []
            # Resolve authoring defaults into operation metadata after catalog validation.
            cards = [
                {**card, **({"package": self.registry.package} if self.registry.package else {}),
                 "allow_fake_ip": False, "official_origin": False, "source": "extensions"}
                for card in current.data["dashboard"]
            ]
            if device_id is None:
                return cards
            view, _ = await self.async_view()
            # Keep matching and reviewed releases in the same catalog snapshot.
            if current is not self.registry.catalog:
                continue
            device = next((device for device in view.devices if device["id"] == device_id), None)
            ids = {
                item["id"] for item in device["applicable_extensions"]
                if item["type"] == "dashboard_card" and item["state"] == "compatible"
            } if device else set()
            return [card for card in cards if card["id"] in ids]

    async def async_cards_for_catalog_device(self, catalog_device_id: str) -> list[dict]:
        """Trusted card records referenced by one catalog device (Supported installs)."""
        detail = await self.async_catalog_device(catalog_device_id)
        if detail is None:
            return []
        wanted = {item["id"] for item in detail["dashboard"]}
        return [card for card in await self.async_card_catalog(None) if card["id"] in wanted]

    async def async_diagnostics(self) -> dict:
        """Export allowlisted data, excluding HA wrapper and registry identity."""
        # A refresh might finish during worker matching. Retry to align aggregate
        # counts with the catalog status reported to the user.
        view, token = await self.async_view()
        status = self.registry.status()
        if token != self.registry.catalog_token():
            view, token = await self.async_view()
            status = self.registry.status()
        discovery = view.counts if token == self.registry.catalog_token() else None
        result = {
            "schema_version": 1,
            "generated_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            "app_version": self.version,
            "ha_version": HA_VERSION,
            "api_version": API_VERSION,
            "readiness": "ready",
            "catalog": {
                "schema_version": status["schema_version"],
                "generated_at": status["generated_at"], "last_checked_at": status["last_checked_at"],
                "freshness": status["freshness"], "last_outcome": status["outcome"],
                "safe_error_code": status["safe_error"],
            },
            "discovery": discovery,
            "recent_events": self.events.snapshot(),
            "dropped_event_count": self.events.dropped,
            "limitations": ["recent_events_reset_on_unload", "excludes_ha_and_other_integration_logs"],
        }
        if len(json.dumps(result, ensure_ascii=False).encode("utf-8")) > DIAGNOSTIC_BYTES:
            result["dropped_event_count"] += len(result["recent_events"])
            result["recent_events"] = []
            result["limitations"].append("event_export_truncated")
        return result


def active_runtime(hass: HomeAssistant) -> Runtime | None:
    """Resolve the live single config entry for every request."""
    for entry in hass.config_entries.async_loaded_entries(DOMAIN):
        if runtime := getattr(entry, "runtime_data", None):
            return runtime
    return None


def _attach_images(rows: list[dict], data: dict, source: str) -> None:
    """Use the existing catalog image identifiers for both list endpoints."""
    # Keep identifiers scoped to the active package.
    images = {item["id"]: image_id(source, item["image"]) for item in data["devices"] if "image" in item}
    for row in rows:
        if row["id"] in images:
            row["image_id"] = images[row["id"]]
