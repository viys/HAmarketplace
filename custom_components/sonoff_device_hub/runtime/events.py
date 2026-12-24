"""Bounded observations shared by HA logging and the local diagnostic export."""

from collections import deque
from datetime import UTC, datetime
import json
import logging
from uuid import UUID, uuid4

_LOGGER = logging.getLogger(__name__)
EVENT_LIMIT = 200
EVENT_BYTES = 128 * 1024

_EVENT_TYPES = {
    "setup": ("lifecycle", "ready", logging.INFO),
    "unload": ("lifecycle", "unloaded", logging.INFO),
    "refresh_start": ("catalog", "started", logging.DEBUG),
    "refresh_200": ("catalog", "updated", logging.INFO),
    "refresh_304": ("catalog", "unchanged", logging.DEBUG),
    "refresh_failure": ("catalog", "failed", logging.WARNING),
    "validation_rejected": ("catalog", "rejected", logging.WARNING),
    "cache_load": ("catalog", "loaded", logging.INFO),
    "cache_load_failure": ("catalog", "failed", logging.WARNING),
    "cache_save": ("catalog", "saved", logging.DEBUG),
    "cache_save_failure": ("catalog", "failed", logging.ERROR),
    "match_counts": ("discovery", "computed", logging.DEBUG),
    "blueprint_preflight": ("blueprint", "planned", logging.DEBUG),
    "blueprint_result": ("blueprint", "verified", logging.INFO),
    "blueprint_failure": ("blueprint", "failed", logging.WARNING),
    "quirk_transition": ("quirk", "processed", logging.INFO),
    "quirk_failure": ("quirk", "failed", logging.WARNING),
    "quirk_bound": ("quirk", "ready", logging.INFO),
}
SAFE_ERRORS = frozenset({
    "timeout", "offline", "fake_ip_blocked", "http_status", "unexpected_encoding", "missing_cache",
    "invalid_json", "duplicate_key", "too_deep", "too_large", "invalid_schema",
    "duplicate_id", "invalid_artifact_url", "invalid_repository", "publisher_mismatch",
    "dangling_reference", "missing_release", "inverted_bounds", "revocation_digest", "release_mutated",
    "invalid_timestamp", "older_revision", "same_revision", "digest_mutation",
    "revision_kind_mismatch", "schema_rollback", "quirk_history_changed",
    "quirk_sequence_rollback", "quirk_revocation_removed",
    "history_limit", "cache_invalid", "cache_write", "cache_read", "rate_limited",
    "invalid_request", "not_ready", "not_found", "stale_catalog", "untrusted_publisher", "local_preview",
    "no_compatible_release", "no_update", "ownership_conflict", "target_unavailable", "target_limit",
    "size_mismatch", "hash_mismatch", "unsafe_artifact", "artifact_unavailable",
    "unsafe_artifact_source", "plan_changed", "plan_expired", "plan_limit",
    "journal_unavailable", "idempotency_conflict", "recovery_required", "backup_unavailable",
    "references_unavailable", "blueprint_in_use", "incompatible_inputs", "forbidden",
    "remove_in_settings", "verification_failed",
    "version_conflict", "verification_pending", "target_changed",
    "digest_mismatch", "identity_mismatch", "invalid_source", "invalid_source_path", "use_zip",
    "zha_not_ready", "zha_not_configured", "incompatible_device", "quirks_disabled", "quirks_not_configured",
    "quirks_restart_required", "quirks_config_unavailable",
    "compatibility_unknown",
})
COUNTERS = (
    "eligible_count", "matched_count", "unknown_count", "excluded_count",
    "missing_evidence", "ambiguous_identity", "catalog_missing", "no_rule",
    "no_blueprint", "release_unavailable", "supported",
)


class EventLog:
    """Maintain the newest sanitized events within count and byte budgets."""

    def __init__(self) -> None:
        """Start with an empty ring and no persisted diagnostic history."""
        self._events = deque()
        self._bytes = 0
        self.dropped = 0

    def record(
        self, code: str, *, correlation: UUID | None = None,
        error: str | None = None, duration_ms: int | None = None,
        revision: int | None = None, counts: dict | None = None,
    ) -> None:
        """Construct fields from known values before either emission sink."""
        event_type = _EVENT_TYPES.get(code)
        if event_type is None:
            return
        component, outcome, level = event_type
        event = {
            "timestamp": datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            "severity": logging.getLevelName(level),
            "component": component,
            "event_code": code,
            "outcome": outcome,
            "correlation_id": (correlation if isinstance(correlation, UUID) else uuid4()).hex,
        }
        if isinstance(error, str) and error in SAFE_ERRORS:
            event["safe_error_code"] = error
        if type(duration_ms) is int:
            event["duration_ms"] = min(120_000, max(0, duration_ms))
        if type(revision) is int and 1 <= revision <= 9_007_199_254_740_991:
            event["revision"] = revision
        if isinstance(counts, dict):
            event["counts"] = {
                key: max(0, min(counts[key], 1_000_000))
                for key in COUNTERS if type(counts.get(key)) is int
            }

        # JSON size plus a separator bounds the ring's contribution to export.
        payload = json.dumps(event, separators=(",", ":"))
        size = len(payload) + 1
        while self._events and (len(self._events) >= EVENT_LIMIT or self._bytes + size > EVENT_BYTES):
            _, evicted = self._events.popleft()
            self._bytes -= evicted
            self.dropped += 1
        self._events.append((event, size))
        self._bytes += size
        _LOGGER.log(level, "Device Hub %s", payload)

    def snapshot(self) -> list[dict]:
        """Return detached event dictionaries for one diagnostic response."""
        return [
            {**event, **({"counts": dict(event["counts"])} if "counts" in event else {})}
            for event, _ in self._events
        ]
