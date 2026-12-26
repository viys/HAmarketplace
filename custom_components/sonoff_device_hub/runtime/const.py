"""Constants for Sonoff Device Hub."""

DOMAIN = "sonoff_device_hub"
NAME = "Sonoff Device Hub"

CONF_EXTENSIONS_REPOSITORY = "extensions_repository"
CONF_EXTENSIONS_REF = "extensions_ref"
CONF_CATALOG_FILE = "catalog_file"
CONF_CATALOG_MODE = "catalog_mode"
CONF_CATALOG_URL = "catalog_url"
CONF_CATALOG_FAKE_IP = "catalog_fake_ip"
CONF_CATALOG_INSTALL = "catalog_install"
CONF_CATALOG_LOCAL_DIGEST = "catalog_local_digest"
CONF_DEVELOPER = "developer"
DEVELOPER_ENV = "SONOFF_DEVICE_HUB_DEVELOPER"

# ---------------------------------------------------------------------------
# Production GitHub hosting (single place to retarget Hub + Extensions)
# ---------------------------------------------------------------------------
# When ownership moves, change DEFAULT_HUB_REPOSITORY and
# DEFAULT_EXTENSIONS_REPOSITORY together, and keep manifest.json
# documentation / issue_tracker in sync (package_marketplace.py verifies).
#
# DEFAULT_EXTENSIONS_REPOSITORY drives:
#   - catalog / quirk / blueprint raw.githubusercontent.com URLs
#   - GitHub blob URLs stored as HA blueprint source_url (Settings → Re-import)
#   - the fallback folder blueprints/automation/<owner>/… when a catalog
#     Blueprint has no import URL, and the journal key when Home Assistant
#     stored that file under <owner>. The folder for a catalog Blueprint comes
#     from its import URL. Do NOT hardcode the owner elsewhere — use
#     ExtensionsSource.blueprint_owner / DEFAULT_EXTENSIONS_OWNER /
#     DEFAULT_EXTENSIONS_REPO_NAME / ExtensionsSource.repository_name.
# DEFAULT_EXTENSIONS_REF is the branch/tag used in those same URLs.
# Config-entry options can override both at runtime; defaults below are the
# production fallback used when options are unset.
DEFAULT_HUB_REPOSITORY = "viys/HAmarketplace"
DEFAULT_EXTENSIONS_REPOSITORY = "viys/HAmarketplace"
DEFAULT_EXTENSIONS_REF = "master"

DEFAULT_HUB_OWNER, DEFAULT_HUB_REPO_NAME = DEFAULT_HUB_REPOSITORY.split("/", 1)
DEFAULT_HUB_URL = f"https://github.com/{DEFAULT_HUB_REPOSITORY}"
DEFAULT_HUB_ISSUES_URL = f"{DEFAULT_HUB_URL}/issues"

DEFAULT_EXTENSIONS_OWNER = DEFAULT_EXTENSIONS_REPOSITORY.split("/", 1)[0]
DEFAULT_EXTENSIONS_REPO_NAME = DEFAULT_EXTENSIONS_REPOSITORY.split("/", 1)[1]
DEFAULT_EXTENSIONS_URL = f"https://github.com/{DEFAULT_EXTENSIONS_REPOSITORY}"
PAGES_BASE_URL = f"https://{DEFAULT_EXTENSIONS_OWNER}.github.io/{DEFAULT_EXTENSIONS_REPO_NAME}"
