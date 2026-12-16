"""Production GitHub hosting defaults for catalog CI and Pages.

Change HUB_REPOSITORY and EXTENSIONS_REPOSITORY when ownership moves.
Keep these aligned with Hub ``runtime/const.py``
(``DEFAULT_HUB_REPOSITORY`` / ``DEFAULT_EXTENSIONS_REPOSITORY`` /
``DEFAULT_EXTENSIONS_REF`` / ``PUBLISHED_CATALOG_URL``).
"""

HUB_REPOSITORY = "viys/sonoff-device-hub"
EXTENSIONS_REPOSITORY = "viys/sonoff-device-hub-extensions"
EXTENSIONS_REF = "master"

EXTENSIONS_OWNER, EXTENSIONS_REPO_NAME = EXTENSIONS_REPOSITORY.split("/", 1)
PAGES_BASE_URL = f"https://{EXTENSIONS_OWNER}.github.io/{EXTENSIONS_REPO_NAME}"
PUBLISHED_CATALOG_URL = f"{PAGES_BASE_URL}/catalog.json"
PREVIEW_CATALOG_URL = f"{PAGES_BASE_URL}/preview/catalog.json"
