"""Own local Dashboard cards and reconcile resource changes after restart."""

import asyncio
from hashlib import sha256
import json
from pathlib import Path
import re
from urllib.parse import unquote, urlsplit

from homeassistant.components.http import StaticPathConfig
from homeassistant.components.lovelace.const import LOVELACE_DATA, MODE_STORAGE
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.storage import Store

from .card_asset import (
    CARD_PREFIX, CardError, asset_url, card_asset_name, owned_file,
    resolve_candidate, verify_file, write_asset,
)
from ..runtime.const import DOMAIN
from ..catalog.registry_schema import is_semver, semver_update_available

_ROUTE_READY = f"{DOMAIN}.card_route"
_DIGEST = re.compile(r"^[a-f0-9]{64}$")
_RELEASE_REPOSITORY = re.compile(
    r"^https://github\.com/([A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/"
    r"[A-Za-z0-9][A-Za-z0-9._-]{0,99})/releases/download/[^/]+/"
)


def card_repository(card: dict) -> str:
    """Use the curated repository, or the owner/repo in a GitHub Release URL."""
    repository = card.get("repository")
    if isinstance(repository, str) and repository:
        return repository
    url = card.get("download_url")
    if not isinstance(url, str):
        return ""
    match = _RELEASE_REPOSITORY.match(url)
    return match.group(1) if match else ""


def card_selection(card: dict) -> str | None:
    """Identify the exact upstream release displayed for confirmation."""
    if package := card.get("package"):
        return sha256(f"{package.digest}:{card['id']}:{package.hashes[card['download_url']]}".encode()).hexdigest()
    if url := card.get("download_url"):
        return sha256(json.dumps([card["id"], card["version"], url]).encode()).hexdigest()
    if not (release := card.get("release")):
        return None
    return sha256(json.dumps([card["id"], release], sort_keys=True).encode()).hexdigest()


class DashboardCards:
    """Serialize HA resource writes across all devices linked to a card."""

    def __init__(self, hass: HomeAssistant) -> None:
        """Keep reviewed assets separate from third-party and user files."""
        self.hass = hass
        self.root = Path(hass.config.path("www", DOMAIN, "cards"))
        self.store: Store[dict] = Store(hass, 1, f"{DOMAIN}.dashboard_cards", atomic_writes=True)
        self.items: dict[str, dict] = {}
        self.lock = asyncio.Lock()
        self.closed = False

    async def async_load(self) -> None:
        """Load the journal and register a route even on HA without /local."""
        self.items = await self.store.async_load() or {}
        if not self.hass.data.get(_ROUTE_READY):
            await self.hass.async_add_executor_job(self.root.mkdir, 0o755, True, True)
            await self.hass.http.async_register_static_paths([
                StaticPathConfig(CARD_PREFIX, str(self.root), False),
            ])
            self.hass.data[_ROUTE_READY] = True

    async def async_close(self) -> None:
        """Wait for in-flight changes before an entry can be reloaded."""
        self.closed = True
        async with self.lock:
            pass

    async def _save(self, card_id: str, item: dict | None) -> None:
        """Commit a changed journal record before publishing it in memory."""
        next_items = dict(self.items)
        if item is None:
            next_items.pop(card_id, None)
        else:
            next_items[card_id] = item
        await self.store.async_save(next_items)
        self.items = next_items

    async def _resources(self):
        """Resolve the live collection because HA can reload YAML resources."""
        lovelace = self.hass.data.get(LOVELACE_DATA)
        if lovelace is None:
            raise CardError("card_resources_unavailable")
        await lovelace.resources.async_get_info()
        return lovelace.resources, lovelace.resource_mode == MODE_STORAGE

    async def _file_exists(self, target: dict | None) -> bool:
        """Check the locally served asset against the recorded release."""
        return target is not None and await self.hass.async_add_executor_job(
            verify_file, self.root, target["url"], target["release"],
        )

    async def _clean_file(self, target: dict | None, collection) -> None:
        """Remove a verified file only when no HA resource references it."""
        if target is None:
            return
        if any(self._path(row["url"]) == target["url"] for row in collection.async_items()):
            return
        if await self._file_exists(target):
            path = await self.hass.async_add_executor_job(owned_file, self.root, target["url"])
            await self.hass.async_add_executor_job(path.unlink, True)

    @staticmethod
    def _path(url: str) -> str:
        """Compare local resource paths while ignoring browser version queries."""
        return unquote(urlsplit(url).path)

    @staticmethod
    def _row(collection, resource_id: str | None):
        """Find an owned storage entry by the ID assigned by HA."""
        return next(
            (row for row in collection.async_items() if resource_id and row.get("id") == resource_id), None,
        )

    async def _persist_resources(self, collection) -> None:
        """Flush HA storage before advancing the card journal."""
        await collection.store.async_save({"items": collection.async_items()})

    async def _settle(self, card_id: str, item: dict, collection, storage: bool) -> dict | None:
        """Resolve an interrupted operation from HA resource state and local digests."""
        pending = item.get("pending")
        if pending is None:
            return item
        active = item["active"]
        target = pending["target"]
        mode = pending["mode"]
        if storage != (mode == "storage"):
            raise CardError("card_ownership_conflict")
        rows = collection.async_items()
        if mode == "yaml":
            # A restart can interrupt staging before the new file exists, with the old row still registered.
            if target and not any(
                self._path(row["url"]) == target["url"] and row["type"] == "module" for row in rows
            ):
                if not await self._file_exists(target):
                    settled = {**item, "pending": None} if active else None
                    await self._save(card_id, settled)
                    return settled
                return item
            if active and any(self._path(row["url"]) == active["url"] for row in rows):
                return item
            resource_id = None
        else:
            row = self._row(collection, item["resource_id"])
            if row is None and target and not item["resource_id"]:
                # A new storage resource may exist before create returned its ID.
                row = next((row for row in rows if row["url"] == target["url"]), None)
            if target and (row is None or row["url"] != target["url"] or row["type"] != "module"):
                if row and (active is None or row["url"] != active["url"] or row["type"] != "module"):
                    raise CardError("card_ownership_conflict")
                await self._clean_file(target, collection)
                settled = {**item, "pending": None} if active else None
                await self._save(card_id, settled)
                return settled
            if target is None and row is not None:
                # Resource removal did not commit. Leave the previous version usable.
                if active is None or row["url"] != active["url"] or row["type"] != "module":
                    raise CardError("card_ownership_conflict")
                settled = {**item, "pending": None}
                await self._save(card_id, settled)
                return settled
            resource_id = row.get("id") if row else None
        if target and not await self._file_exists(target):
            raise CardError("card_ownership_conflict")
        if mode == "storage":
            await self._persist_resources(collection)
        await self._clean_file(active, collection)
        settled = {**item, "active": target, "resource_id": resource_id, "pending": None} if target else None
        await self._save(card_id, settled)
        return settled

    def _card_prefix(self, card_id: str) -> str:
        """Hub-owned URL namespace for one card id."""
        return f"{CARD_PREFIX}/{card_id}/"

    def _adopt_hub_resource(self, collection, card: dict) -> dict | None:
        """Rebuild journal ownership when a Hub card URL still exists in Lovelace."""
        card_id = card["id"]
        prefix = self._card_prefix(card_id)
        for row in collection.async_items():
            if row.get("type") != "module":
                continue
            path = self._path(row["url"])
            if not path.startswith(prefix):
                continue
            parts = path[len(CARD_PREFIX) + 1:].split("/")
            if len(parts) != 3 or parts[0] != card_id or not _DIGEST.fullmatch(parts[1]):
                continue
            digest = parts[1]
            release = {
                "tag": digest[:12],
                "sha256": digest,
                "asset": parts[2],
                "sequence": 1,
                "withdrawn": False,
            }
            return {
                "card": {key: card[key] for key in ("id", "title", "element", "author", "repository")
                         if key in card},
                "active": {"url": path, "release": release},
                "resource_id": row.get("id"),
                "pending": None,
            }
        return None

    def _describe(
        self, card: dict, item: dict | None, collection, candidate: dict | None = None,
    ) -> dict:
        """Expose one shared card state with safe install and setup information."""
        active = item["active"] if item else None
        pending = item.get("pending") if item else None
        asset = card_asset_name(card) if "id" in card else (
            active["release"]["asset"] if active else ""
        )
        known_files = {name for name in (asset,) if name}
        known_paths: set[str] = set()
        hub_prefix = self._card_prefix(card["id"]) if "id" in card else f"{CARD_PREFIX}/"
        if active:
            known_paths.add(active["url"])
            known_files.add(active["release"]["asset"])
        if candidate:
            known_paths.add(asset_url(card["id"], candidate))
        # Only non-Hub resources with the same module filename count as foreign.
        external = any(
            (path := self._path(row["url"])).rsplit("/", 1)[-1] in known_files
            and path not in known_paths
            and not path.startswith(hub_prefix)
            for row in collection.async_items()
        )
        source = card.get("source") or ("github_release" if card.get("repository") else "extensions")
        catalog_version = card.get("version")
        catalog_release = card.get("release")
        installed_version = None
        if active:
            recorded = active["release"]
            label = recorded.get("version") or recorded.get("tag")
            if isinstance(label, str) and label != recorded["sha256"][:12]:
                normalized = label.removeprefix("v") if source == "github_release" else label
                installed_version = normalized if is_semver(normalized) else None
        semver_update = semver_update_available(
            installed_version, catalog_version if isinstance(catalog_version, str) else None,
        )
        digest_update = (
            candidate is not None
            and source != "extensions"
            and (active is None or candidate["sha256"] != active["release"]["sha256"])
        )
        available = semver_update or digest_update
        blocked_tags = set(card.get("blocked_tags") or ())
        blocked_digests = set(card.get("blocked_sha256") or ())
        candidate_digest = (
            candidate["sha256"] if candidate and available and not external and pending is None else None
        )
        candidate_tag = None
        if catalog_release and not external and pending is None:
            candidate_tag = catalog_release["tag"]
        elif card.get("download_url") and not external and pending is None:
            candidate_tag = catalog_version
        elif available and not external and pending is None:
            candidate_tag = (
                catalog_version if source == "extensions" and isinstance(catalog_version, str)
                else candidate["tag"] if candidate else None
            )
        installed_tag = None
        if active:
            installed_tag = active["release"].get("tag")
            if (
                isinstance(installed_tag, str)
                and installed_tag == active["release"]["sha256"][:12]
            ):
                installed_tag = None
        return {
            "id": card["id"], "title": card["title"], "element": card.get("element", card["id"]),
            "author": card.get("author", ""), "repository": card_repository(card),
            "source": source,
            "state": ("yaml_pending" if pending else "external" if external else "installed" if active else "available"),
            "installed_version": (
                installed_version if isinstance(installed_version, str) and is_semver(installed_version) else None
            ),
            "available_version": catalog_version if isinstance(catalog_version, str) and is_semver(catalog_version) else None,
            "update_available": semver_update,
            "installed_tag": installed_tag,
            "candidate_digest": candidate_digest,
            "candidate_tag": candidate_tag,
            "candidate_key": card_selection(card),
            "installable": bool(card["download_url"]) if "download_url" in card else "release" not in card or bool(catalog_release),
            "resource_url": pending["target"]["url"] if pending and pending["target"] else None,
            "previous_url": active["url"] if active else None,
            "owned": item is not None,
            "withdrawn": bool(active and (
                active["release"]["sha256"] in blocked_digests
                or active["release"]["tag"] in blocked_tags
            )),
        }

    async def _live_candidate(self, card: dict) -> dict | None:
        """Resolve tip bytes; treat download failures as no candidate."""
        if "source" not in card:
            return None
        try:
            return await resolve_candidate(card)
        except CardError:
            return None

    async def async_list(self, cards: list[dict], *, installed_only: bool = False) -> list[dict]:
        """Read state and settle pending work when the resource collection is available."""
        async with self.lock:
            collection, storage = await self._resources()
            by_id = {card["id"]: card for card in cards}
            if installed_only:
                by_id = {card_id: by_id.get(card_id, item["card"]) for card_id, item in self.items.items()}
            result = []
            for card_id, card in by_id.items():
                item = self.items.get(card_id)
                if item is None and "id" in card:
                    orphan = self._adopt_hub_resource(collection, card)
                    if orphan is not None:
                        await self._save(card_id, orphan)
                        item = orphan
                if item is not None:
                    try:
                        item = await self._settle(card_id, item, collection, storage)
                        if item and item["active"] and not await self._file_exists(item["active"]):
                            raise CardError("card_ownership_conflict")
                        if storage and item and item["active"]:
                            row = self._row(collection, item["resource_id"])
                            if row is None or row["url"] != item["active"]["url"] or row["type"] != "module":
                                raise CardError("card_ownership_conflict")
                    except (CardError, HomeAssistantError, OSError):
                        result.append({**self._describe(card, self.items.get(card_id), collection),
                                       "state": "conflict", "candidate_digest": None, "candidate_tag": None})
                        continue
                if item is not None or not installed_only:
                    # Catalog + local ownership only; tip bytes resolve on Install/Update.
                    result.append(self._describe(card, item, collection))
            return result

    async def async_change(
        self, card_id: str, resolve_card, *, digest: str | None = None,
        selection: str | None = None, remove: bool = False,
    ) -> dict:
        """Install or update from the live tip, or remove a Hub-owned card."""
        async with self.lock:
            if self.closed:
                raise CardError("card_resources_unavailable")
            card = await resolve_card()
            collection, storage = await self._resources()
            item = self.items.get(card_id)
            if item:
                item = await self._settle(card_id, item, collection, storage)
            if item and item.get("pending"):
                pending_target = item["pending"]["target"]
                if not remove or pending_target is None or any(
                    self._path(row["url"]) == pending_target["url"] for row in collection.async_items()
                ):
                    raise CardError("card_operation_pending")
                # Allow cancelling a staged YAML asset before users add its resource.
                previous_card = item["card"]
                await self._clean_file(pending_target, collection)
                item = {**item, "pending": None} if item["active"] else None
                await self._save(card_id, item)
                if item is None:
                    return self._describe(card or previous_card, item, collection)
            if remove and item is None:
                raise CardError("card_ownership_conflict")
            if card is None:
                if not remove:
                    raise CardError("card_incompatible")
                card = item["card"]
            if not remove and ("release" in card or "download_url" in card) and (
                not selection or card_selection(card) != selection
            ):
                raise CardError("card_selection_changed")
            active = item["active"] if item else None
            resource_id = item["resource_id"] if item else None
            if storage and item is not None:
                row = self._row(collection, resource_id)
                if row is None and remove:
                    resource_id = None
                elif row is None or row["url"] != active["url"] or row["type"] != "module":
                    raise CardError("card_ownership_conflict")
            target = None
            raw = None
            if not remove:
                candidate = await resolve_candidate(card)
                # List no longer prefetches tips; omit sha256 to install the live tip now.
                if digest is None:
                    digest = candidate["sha256"]
                elif digest != candidate["sha256"]:
                    raise CardError("card_ownership_conflict")
                status = self._describe(card, item, collection, candidate)
                if active and digest == active["release"]["sha256"] and await self._file_exists(active):
                    return status
                if status["state"] == "external":
                    raise CardError("card_ownership_conflict")
                if status["candidate_digest"] is not None and status["candidate_digest"] != digest:
                    raise CardError("card_ownership_conflict")
                release = {
                    "tag": str(candidate["tag"] if "release" in card or "download_url" in card else card.get("version") or candidate["tag"]),
                    "version": card.get("version") if isinstance(card.get("version"), str) else None,
                    "sha256": candidate["sha256"],
                    "asset": candidate["asset"], "sequence": 1, "withdrawn": False,
                }
                target = {"url": asset_url(card_id, release), "release": release}
                raw = candidate["raw"]
                # A catalog refresh or a device change can happen during the download.
                current = await resolve_card()
                if current is None or current.get("id") != card.get("id"):
                    raise CardError("card_incompatible")
                if self._describe(card, item, collection, candidate)["state"] == "external":
                    raise CardError("card_ownership_conflict")
            entry = {
                "card": {key: card[key] for key in ("id", "title", "element", "author", "repository")
                         if key in card},
                "active": active, "resource_id": resource_id,
                "pending": {"mode": "storage" if storage else "yaml", "target": target},
            }
            await self._save(card_id, entry)
            if target:
                try:
                    await self.hass.async_add_executor_job(
                        write_asset, self.root, target["url"], target["release"], raw,
                    )
                except (CardError, OSError):
                    # HA resources have not changed yet. Restore the prior record for a retry.
                    await self._save(card_id, item)
                    raise
            if storage:
                # Another installer or an HA administrator may edit resources while staging.
                if resource_id:
                    row = self._row(collection, resource_id)
                    if row is None or row["url"] != active["url"] or row["type"] != "module":
                        raise CardError("card_ownership_conflict")
                if target and self._describe(card, item, collection, {
                    "tag": target["release"]["tag"], "sha256": target["release"]["sha256"],
                    "asset": target["release"]["asset"],
                })["state"] == "external":
                    raise CardError("card_ownership_conflict")
                if target and resource_id:
                    await collection.async_update_item(resource_id, {"url": target["url"]})
                elif target:
                    await collection.async_create_item({"res_type": "module", "url": target["url"]})
                elif resource_id:
                    await collection.async_delete_item(resource_id)
            item = await self._settle(card_id, entry, collection, storage)
            return self._describe(card, item, collection)

