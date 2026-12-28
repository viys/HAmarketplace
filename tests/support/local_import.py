"""Bind packaged Blueprint import URLs to the Hub /local/ folder used in tests."""

HOST = "127.0.0.1"
BASE = "http://127.0.0.1:8123"


def local_import_url(extension_id: str) -> str:
    """Return the instance import address for one packaged Blueprint."""
    return f"{BASE}/local/sonoff_device_hub/blueprints/{extension_id}.yaml"


def bind_local_blueprints(data: dict) -> dict:
    """Rewrite catalog Blueprint import URLs the same way a loaded package does."""
    for key, entry in (data.get("blueprints") or {}).items():
        if isinstance(entry, dict):
            entry["import_url"] = local_import_url(key)
    return data
