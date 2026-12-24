"""Track additions to each catalog's device bindings and who has seen them."""

import asyncio
from hashlib import sha256
import json
import logging
from uuid import uuid4

from homeassistant.helpers.storage import Store

from .const import DEFAULT_EXTENSIONS_REPOSITORY, DOMAIN
from .discovery import DiscoveryView
from ..catalog.registry import Registry

_LOGGER = logging.getLogger(__name__)


def _bindings(data: dict, include_cards: bool) -> tuple[set[str], set[str]]:
    """Index the whole validated catalog, including models not yet paired in HA."""
    available, unavailable = set(), set()
    cards = {card["id"]: card for card in data["dashboard"]} if include_cards else {}
    for device in data["devices"]:
        model = device["id"]
        integrations = {rule["integration"] for rule in device["match_rules"]}
        for key, platforms in device["blueprints"].items():
            for integration in platforms:
                available.add(f"{model}:{integration}:blueprint:{key}")
        if "zha" in integrations:
            for key in device.get("quirks", []):
                available.add(f"{model}:zha:zha_quirk:{key}")
        for key in device.get("dashboard", []):
            if card := cards.get(key):
                target = available if card.get("download_url") else unavailable
                for integration in card["integrations"]:
                    target.add(f"{model}:{integration}:dashboard_card:{key}")
    return available, unavailable


class ExtensionDiscovery:
    """Keep one shared baseline per logical source and readers per added binding."""

    def __init__(self, registry: Registry) -> None:
        """Own only discovery metadata, independently of installation journals."""
        self.registry = registry
        self.store = Store(registry.hass, 1, f"{DOMAIN}.extension_discovery", private=True,
                           atomic_writes=True, serialize_in_event_loop=False)
        self._lock = asyncio.Lock()
        self._state: dict | None = None
        self._catalog = None
        self._available: set[str] = set()
        self._snapshot = ""
        self.revision = 0

    async def _load(self) -> dict:
        """Validate saved state before using it as a comparison baseline."""
        state = await self.store.async_load()
        if state is None:
            return {"active": None, "sources": {}}
        if (not isinstance(state, dict) or not isinstance(state.get("sources"), dict)
                or state.get("active") not in state["sources"]):
            raise ValueError("Invalid discovery state")
        for bindings in state["sources"].values():
            if not isinstance(bindings, dict) or not all(
                key.count(":") == 3 and (readers is None or (
                    isinstance(readers, list) and all(isinstance(user, str) for user in readers)
                )) for key, readers in bindings.items()
            ):
                raise ValueError("Invalid discovery bindings")
        return state

    async def _save(self, state: dict) -> None:
        """Publish a change only after HA confirms the complete atomic write."""
        await self.store.async_save(state)
        if await self.store.async_load() != state:
            raise OSError("Discovery state was not saved")
        self._state = state
        self.revision += 1

    async def async_catalog_changed(self) -> None:
        """Compare committed catalogs only, never previews or the current HA inventory."""
        async with self._lock:
            registry = self.registry
            current = registry.catalog
            if not current or not current.data.get("devices"):
                return
            # ZIP digests identify content, not a source. Never persist a custom URL.
            source = registry.mode or "official"
            if source == "custom" or registry.catalog_file:
                source = sha256(registry.source_key.encode()).hexdigest()
            try:
                if self._state is None:
                    self._state = await self._load()
                available, unavailable = await registry.hass.async_add_executor_job(
                    _bindings, current.data, registry.source.repository.casefold() == DEFAULT_EXTENSIONS_REPOSITORY.casefold(),
                )
                if current is not registry.catalog or not (available or unavailable):
                    return
                sources = self._state["sources"]
                previous = sources.get(source)
                # First switch compares against the outgoing catalog, never its readers.
                baseline = previous if previous is not None else sources.get(self._state["active"])
                known = previous or {}
                # None means original binding. An empty reader list means new for everyone.
                bindings = {
                    key: known[key] if key in known else ([] if baseline is not None and key not in baseline else None)
                    for key in available
                }
                # A temporary lack of a release must not forget an existing card.
                for key in unavailable:
                    if baseline is not None and key in baseline:
                        bindings[key] = known.get(key)
                changed = source != self._state["active"] or previous != bindings
                if changed:
                    await self._save({"active": source, "sources": {**sources, source: bindings}})
                if changed or available != self._available or not self._snapshot:
                    self._snapshot = uuid4().hex
                self._available = available
                self._catalog = current
            except Exception:
                # Discovery is optional. Never invalidate a good catalog or block an update.
                self._catalog = None
                _LOGGER.warning("Unable to load or save extension discovery state")

    def additions(self) -> set[str] | None:
        """Return catalog additions independently of individual panel receipts."""
        # Never compare a partially loaded snapshot with another catalog.
        if not self._state or self._catalog is None or self._catalog is not self.registry.catalog:
            return None
        bindings = self._state["sources"][self._state["active"]]
        return {key for key in self._available if bindings[key] is not None}

    def matches(self, view: DiscoveryView, device: dict) -> dict[tuple[str, str], str]:
        """Resolve the exact associations displayed for a local device."""
        matches = {}
        device_id = device["id"]
        integration = device["integration"]
        first_quirk = True
        for item in device["applicable_extensions"]:
            if item["state"] != "compatible":
                continue
            kind, key = item["type"], item["id"]
            # get_quirk displays only the first compatible Quirk.
            if kind == "zha_quirk":
                if not first_quirk:
                    continue
                first_quirk = False
            model = (view.card_models[device_id, key] if kind == "dashboard_card"
                     else view.supported_models[device_id])
            binding = f"{model}:{integration}:{kind}:{key}"
            if binding in self._available:
                matches[kind, key] = binding
        return matches

    def _eligible(self, view: DiscoveryView, device: dict, user: str) -> tuple[str, dict[tuple[str, str], str]]:
        """Bind a snapshot to this administrator, device and exact displayable associations."""
        # Only authenticated panel requests need a receipt token.
        matches = self.matches(view, device)
        token = sha256(json.dumps([self._snapshot, user, device["id"], *matches.values()]).encode()).hexdigest()
        return token, matches

    def annotate(self, view: DiscoveryView, user: str) -> None:
        """Add unseen items to this request's My Devices rows without touching Supported."""
        if not self._state or self._catalog is None or self._catalog is not self.registry.catalog:
            return
        bindings = self._state["sources"][self._state["active"]]
        for device in view.devices:
            token, matches = self._eligible(view, device, user)
            new = [
                {"type": kind, "id": key} for (kind, key), binding in matches.items()
                if bindings[binding] is not None and user not in bindings[binding]
            ]
            if new:
                device.update(new_extensions=new, discovery_token=token)

    async def async_seen(self, view: DiscoveryView, user: str, msg: dict) -> bool:
        """Merge just the rendered items, rejecting stale, foreign or unrelated selections."""
        async with self._lock:
            if not self._state or self._catalog is None or self._catalog is not self.registry.catalog:
                return False
            device = next((row for row in view.devices if row["id"] == msg["device_id"]), None)
            if not device:
                return False
            token, matches = self._eligible(view, device, user)
            if token != msg["discovery_token"]:
                return False
            source = self._state["active"]
            sources = self._state["sources"]
            bindings = sources[source]
            changes = {}
            for item in msg["extensions"]:
                binding = matches.get((item["type"], item["id"]))
                if not binding or (readers := bindings.get(binding)) is None:
                    return False
                if user not in readers:
                    changes[binding] = [*readers, user]
            if changes:
                try:
                    await self._save({"active": source, "sources": {**sources, source: {**bindings, **changes}}})
                except Exception:
                    _LOGGER.warning("Unable to save seen extensions")
                    return False
            return True
