"""Persist Blueprint ownership, previous bytes and one in-flight operation through HA."""

from copy import deepcopy
import re

from homeassistant.core import CoreState, HomeAssistant
from homeassistant.helpers.storage import Store

from ..runtime.const import DOMAIN
from ..catalog.registry_schema import is_semver


_STORE_KEY = f"{DOMAIN}.blueprint_lifecycle"
_HISTORY_LIMIT = 100
# Each record can carry a one-MiB previous artifact, encoded in the private store.
MAX_INSTALLED = 32
_ID = re.compile(r"[a-f0-9]{32}")
_DIGEST = re.compile(r"[a-f0-9]{64}")
_ACTION = {"install", "update", "restore", "remove"}
_TERMINAL = {"succeeded", "failed", "rolled_back", "recovery_required"}


class JournalError(ValueError):
    """An unreadable or unconfirmed journal must block further mutation."""


def _valid_installed(record: object) -> bool:
    if not isinstance(record, dict) or not isinstance(record.get("digest"), str) or not _DIGEST.fullmatch(record["digest"]):
        return False
    version = record.get("version")
    if not isinstance(version, str) or not (is_semver(version) or _DIGEST.fullmatch(version)):
        return False
    backup = record.get("backup")
    if backup is None:
        return True
    return isinstance(backup, dict) and isinstance(backup.get("version"), str) and isinstance(
        backup.get("digest"), str,
    ) and _DIGEST.fullmatch(backup["digest"]) and isinstance(backup.get("content"), str)


def _valid_result(entry: object) -> bool:
    """Check result identities and state before accepting persisted idempotency."""
    return (
        isinstance(entry, dict) and set(entry) == {"owner", "key", "plan_id", "operation_id", "action", "state", "error"}
        and all(isinstance(entry[key], str) and _ID.fullmatch(entry[key])
                for key in ("owner", "key", "plan_id", "operation_id"))
        and isinstance(entry["action"], str) and entry["action"] in _ACTION
        and isinstance(entry["state"], str) and entry["state"] in _TERMINAL
        and (entry["error"] is None or isinstance(entry["error"], str) and len(entry["error"]) <= 48)
    )


class BlueprintJournal:
    """Keep one prepared operation durable until its outcome is persisted."""

    def __init__(self, hass: HomeAssistant) -> None:
        """Use HA-managed atomic storage with private file permissions."""
        self.hass = hass
        self._store = Store(hass, 1, _STORE_KEY, private=True, atomic_writes=True, serialize_in_event_loop=False)
        self._data = None

    async def async_load(self) -> None:
        """Refuse malformed saved state without overwriting prior recovery evidence."""
        try:
            data = await self._store.async_load()
            if data is None:
                data = {"installed": {}, "results": [], "pending": None}
            if (
                not isinstance(data, dict) or set(data) != {"installed", "results", "pending"}
                or not isinstance(data["installed"], dict) or not isinstance(data["results"], list)
                or len(data["installed"]) > MAX_INSTALLED
                or len(data["results"]) > _HISTORY_LIMIT or not all(map(_valid_result, data["results"]))
                or any(not _valid_installed(record) for record in data["installed"].values())
                or data["pending"] is not None and not isinstance(data["pending"], dict)
            ):
                raise JournalError("journal_unavailable")
        except (OSError, ValueError, TypeError):
            raise JournalError("journal_unavailable") from None
        self._data = data

    @property
    def state(self) -> dict:
        """Return a detached copy so aborted mutations cannot alter ownership."""
        if self._data is None:
            raise JournalError("journal_unavailable")
        return deepcopy(self._data)

    async def _async_persist(self, data: dict) -> None:
        """Confirm HA read-back because native Store may log a failed write."""
        if self.hass.state is CoreState.stopping:
            raise JournalError("journal_unavailable")
        try:
            # Do not advance in-memory ownership without a confirmed native write.
            await self._store.async_save(data)
            if await self._store.async_load() != data:
                raise JournalError("journal_unavailable")
        except (OSError, ValueError, TypeError):
            raise JournalError("journal_unavailable") from None
        self._data = data

    async def async_begin(self, pending: dict) -> None:
        """Record the approval, target and recovery data before any mutation."""
        state = self.state
        if state["pending"] is not None:
            raise JournalError("recovery_required")
        state["pending"] = pending
        await self._async_persist(state)

    async def async_clear_orphaned_pending(self) -> bool:
        """Drop a pending op that has no rollback payload so later plans are not blocked."""
        state = self.state
        pending = state["pending"]
        if not isinstance(pending, dict):
            return False
        if pending.get("after_digest") is not None or pending.get("before_content") is not None:
            return False
        state["pending"] = None
        await self._async_persist(state)
        return True

    async def async_discard_orphan_pending(self) -> bool:
        """Drop a failed pending op that has no rollback payload so Hub is not stuck."""
        state = self.state
        pending = state["pending"]
        if not isinstance(pending, dict):
            return False
        if pending.get("after_digest") is not None or pending.get("before_content") is not None:
            return False
        state["pending"] = None
        await self._async_persist(state)
        return True

    async def async_finish(self, result: dict, extension_id: str, record: dict | None, *, retain: bool = False) -> None:
        """Commit verified ownership and bounded results together with journal state."""
        if not _valid_result(result):
            raise JournalError("journal_unavailable")
        state = self.state
        if not isinstance(state["pending"], dict) or state["pending"].get("operation_id") != result["operation_id"]:
            raise JournalError("journal_unavailable")
        if not retain:
            state["pending"] = None
            if record is None:
                state["installed"].pop(extension_id, None)
            else:
                state["installed"][extension_id] = record
            if len(state["installed"]) > MAX_INSTALLED:
                raise JournalError("journal_unavailable")
        results = [item for item in state["results"] if item["operation_id"] != result["operation_id"]]
        state["results"] = [*results, result][-_HISTORY_LIMIT:]
        await self._async_persist(state)
