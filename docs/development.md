# Sonoff Device Hub development guide

English · [简体中文](zh-CN/development.zh-CN.md)

The Hub is the Home Assistant integration, management panel, device matching, catalog reader, and extension lifecycle. Device matching data, Blueprints, Quirk sources, and Dashboard cards live under `extensions/`. Verify changes in an isolated Home Assistant instance. [Contributing](../CONTRIBUTING.md)

## Panel loading

Each `get_overview` load scans and matches devices once for My Devices and Supported Devices, with up to 100 rows per page across both lists. Hub isolates each paged result by administrator and request. It keeps up to eight unfinished results and releases each after the last page or 30 seconds of inactivity. If catalog, inventory, update or read status changes invalidate a cursor, the panel retries once from the first page.

The panel renders without waiting for `compare_extension_updates` to check local files. Each check batches Blueprint reads into one background job. A catalog switch or a change to the set of available updates triggers a list refresh. Returning from a detail also refreshes devices and user receipts.

## Local build

Run these commands from the repository root. The frontend uses **Node.js 24** and npm. Local packaging uses Python. Python unit tests need an environment that can import Home Assistant and the ZHA dependencies. Browser tests use Playwright Chromium. [Frontend scripts](../frontend/package.json) · [Test index](../tests/README.md)

### Build the management panel

```sh
npm --prefix frontend ci
npm --prefix frontend run typecheck
npm --prefix frontend run lint
npm --prefix frontend run build
```

The frontend entry is [`frontend/src/panel.ts`](../frontend/src/panel.ts). Home Assistant still registers only `sonoff-device-hub`. Internal page hosts live in [`frontend/src/hub-app-bar.ts`](../frontend/src/hub-app-bar.ts), [`frontend/src/hub-device-list.ts`](../frontend/src/hub-device-list.ts), [`frontend/src/hub-device-detail.ts`](../frontend/src/hub-device-detail.ts), [`frontend/src/hub-installed-cards.ts`](../frontend/src/hub-installed-cards.ts) and [`frontend/src/hub-catalog-source.ts`](../frontend/src/hub-catalog-source.ts). Shared control fallbacks are in [`frontend/src/panel-controls.ts`](../frontend/src/panel-controls.ts). Shared Dashboard card markup is in [`frontend/src/hub-cards.ts`](../frontend/src/hub-cards.ts). Panel styles live in [`frontend/src/panel-styles.ts`](../frontend/src/panel-styles.ts). Hub pages use `/sonoff-device-hub` with one of `device`, `model` or `view=supported|source|cards`. History entries keep list filters and scroll in `history.state.sonoffDeviceHub`. Vite writes `panel.js` and `THIRD_PARTY_LICENSES.md` to `custom_components/sonoff_device_hub/frontend/`. After TypeScript changes, rebuild before browser tests or packaging. [Vite config](../frontend/vite.config.ts)

The panel uses HA theme variables for typography, colors, corners and shadows. At module load it picks registered `ha-icon-button`, `ha-input` and `ha-button` controls, falling back to HTML buttons and search inputs. The detail summary uses `ha-card`. More actions uses `ha-dropdown` and `ha-dropdown-item`. Handle `wa-select` once for both pointer and keyboard actions. If either element is missing, the browser handles the menu as an HTML popover. The app bar uses `ha-icon-button-arrow-prev` for Back and `ha-menu-button` for the sidebar toggle when those elements are registered. Otherwise it keeps `ha-icon-button` or an HTML button with the same Material Design icons.

My Devices pairs `ha-input` with `ha-select` and reads the integration from the `selected` event. If either control is missing, both use HTML. Status filters use `ha-tab-group` and `ha-tab-group-tab` with counts and an underline for the active tab. They use the `wa-tab-show` event and fall back to HTML buttons if either component is unavailable. On narrow screens, Clear filters uses a labeled icon and detail actions move below their description. Extension types and status indicators use `ha-icon`. Most text actions use plain `ha-button` controls. The model list toggle uses an HTML button so the focusable element exposes `aria-expanded`. The toolbar reserves room for three-digit counts. If translated filters need more room, search and integration move together to a separate row. Preview, restart and error messages use `ha-alert`. Loading and reconnection keep their short status text. Catalog source uses two equal-width HA tabs with icons with HTML radio buttons as a fallback. Switching tabs discards a pending ZIP preview without saving. The HTML file picker, warning alert and submit button keep activation explicit. In Supported, a circular up arrow beside the extension count indicates an available update. Check a direct visit and a reload in isolated HA as well as the standalone browser tests. ZHA and Zigbee2MQTT dots keep their colors across themes. The Supported grid hides the dots at 41rem and below. Details always show them.

The panel and config flow support 18 languages. The panel follows the Home Assistant user language and falls back to English. Keep one JSON file per language with matching keys and placeholders in [`frontend/src/locales/`](../frontend/src/locales/). Config flow translations live in [`translations/`](../custom_components/sonoff_device_hub/translations). Blueprint names, card titles, model names and device names stay in their original language. Keep the instance-wide notification labels in `runtime/extension_notifications.py` aligned with the panel locales. Resolve the instance language only when rendering a changed digest.

Register each language in `frontend/src/strings.ts` and list its config flow JSON in `tools/package/package_marketplace.py`. Count templates must include `{count}` and provide `one` and `other`, plus `few` for Polish, Russian and Czech. The panel selects forms using integer plural rules and uses `other` for all remaining categories.

### Build a local ZIP

```sh
python tools/package/package_local.py
```

The script builds the panel, reads the version from [`manifest.json`](../custom_components/sonoff_device_hub/manifest.json), and writes `sonoff_device_hub.zip` and `SHA256SUMS.txt` under `dist/<version>/`. If the frontend dependency directory is missing, the script runs `npm ci`. If the lockfile changed, run the install command above first.

Extract the ZIP into `custom_components/sonoff_device_hub/` under an isolated Home Assistant configuration directory, and confirm that it contains `manifest.json`, `frontend/panel.js`, and `bundled/extensions.zip`. Restart Home Assistant, add the **Sonoff Device Hub** integration, and open the sidebar panel with an administrator account. If the panel fails to load, check the Home Assistant log and the built files in the installed directory first. [Package script](../tools/package/package_local.py) · [Installation](../README.md)

When packaging pinned Quirk scripts, the generator uses Hub’s static Quirk checks and rejects a manufacturer/model registered by multiple scripts, including aliases. Keep one owner for every registration.

### Build a local extension source

Run from the repository root. The first command packages all declared resources. For the second, put your edited script at the example path or substitute its path.

```sh
python -m tools.package.package_extensions
python -m tools.package.package_extensions --quirk snzb-02dr2-quirk=build/local-extensions/snzb02dr2.py
python -m tools.package.package_extensions --refresh
python -m tools.package.package_extensions --offline
```

Use the ZIP under `build/local-extensions/` as a Hub source only after developer mode is enabled. Keep the integration installer separate. After packaging, all installation files are in the ZIP. Share only resources you can redistribute.

Local packaging caches verified upstream Quirks in `.cache/extensions/` (ignored by Git). A normal build downloads only missing, invalid or changed Quirk sources. With a complete cache it makes no GitHub requests. The command prints each pin and whether it was cached or downloaded. Set `GH_TOKEN` if anonymous GitHub requests are rate limited.

- Use `--refresh` to revalidate pinned Quirks. Each successful download replaces its own cache entry. A failed refresh stops packaging.
- Use `--offline` to prohibit network access. Missing or unusable entries stop packaging and identify the resource. Run a normal build online once to populate the cache. The two flags are mutually exclusive.
- Blueprints, SONOFF Dashboard files and explicit `--quirk` overrides always come from the working files. Overrides never replace cached upstream scripts.

The ZIP and its companion `catalog.json` contain identical UTF-8 JSON with two-space indentation. The companion file always reflects the latest successful build. Each local generation sets `built_at` in UTC, e.g. `2026-12-18T07:30:42Z` gives `sonoff-extensions-local-20261218T073042Z.zip`. Same-second collisions add `-1`, `-2`, etc. Hub ignores catalog fields it does not recognize. A schema 1 catalog may omit `built_at`; packaging always writes it. Catalog generation and CI reject unknown fields.

Hub packaging builds the same ZIP format and stores it at `custom_components/sonoff_device_hub/bundled/extensions.zip` inside `sonoff_device_hub.zip`. Ordinary installs load that archive. Bundled and Local ZIP catalogs both publish Blueprint YAML to `config/www/sonoff_device_hub/blueprints/<id>.yaml`, which Home Assistant serves at `/local/sonoff_device_hub/blueprints/<id>.yaml` without a sign-in. Quirk, Dashboard, and image files stay in the Hub private directory. The import address is the instance’s internal URL plus that path, for example `http://127.0.0.1:8123/local/sonoff_device_hub/blueprints/door_window_link_tp_wgzba.yaml`. Hub reads Blueprints, Quirks, Dashboard modules, and images from the active package and does not download them from GitHub at runtime.

Developer mode can install a working-tree ZIP from **More actions → Catalog source → Local ZIP** after `sonoff_device_hub: developer: true` in `configuration.yaml` or `SONOFF_DEVICE_HUB_DEVELOPER=1`. The upload is previewed first and does not install extensions. Confirming it switches the catalog and republishes the Blueprint YAML. The first time `www` is created, restart Home Assistant if the static file cannot be read. For Local ZIP, upload the ZIP again after that restart. Returning to the bundled catalog republishes the bundled Blueprint YAML. Installed blueprints, quirks, and cards remain. Close any open blueprint import dialog and open it again from the Hub; the old dialog can still show the previous preview. Upload a new ZIP from Catalog source to replace a Local ZIP.

### Supported product images

Hub packaging stores each referenced image at `devices/images/<name>.png` inside the extensions ZIP and reads it privately. Include each referenced file once. Keep the 32 MiB archive and 128 MiB unpacked limits. See [artwork rules](../CONTRIBUTING.md#optional-product-artwork).

My Devices and Supported share artwork across their lists and detail pages through the admin endpoint `/api/sonoff_device_hub/images/{image_id}`. Hub reads validated PNGs from the active package. The panel keeps decoded images in memory until the browser page reloads, including after you leave Hub, and releases an image when the catalog stops referencing it. Never reuse a path for different content. A change of artwork leaves extension versions and associations untouched.

## Run tests

| Test | How to run it and what it covers |
| --- | --- |
| Frontend static checks | `npm --prefix frontend run typecheck` and `npm --prefix frontend run lint` check types and lint. |
| Panel browser tests | After the build, run `npm --prefix frontend test`. The command discovers `tests/browser/**/*.test.mjs`. Shared launch helpers live in `tests/browser/common/`. Playwright Chromium and simulated Home Assistant responses cover the device list, catalog source, panel actions, Hub URLs and browser history. |
| Python unit tests | In an environment with Home Assistant and ZHA dependencies, run `python -B -m unittest discover -s tests`. This covers catalog load, device matching, Blueprints, Quirks, Dashboard cards, and diagnostics. |
| Isolated HA Quirk acceptance | Run `pwsh -File tests/ha/run-quirk-restart.ps1`. The test on loopback port `18130` checks permissions, confirmation and native ZHA cluster changes after each restart for install, update and uninstall. It uses a simulated device without a radio. |
| Isolated HA Dashboard acceptance | Run `pwsh -File tests/ha/run-dashboard-cards.ps1 -Mode storage` and repeat with `-Mode yaml` on loopback ports `18155` and `18156`. Both test Hub resource management with two simulated devices and one SONOFF module selected from compatible device bindings in the working tree or a trusted `-ExtensionsZip <path>`. Both send damaged module bytes, verify that the original resource still works and retry the update. Storage also reloads the open Supported model after the catalog changes. YAML reloads a resource include. The tests do not operate a card's controls. |

Use PowerShell 7, Node.js 24, the frontend dependencies, Playwright Chromium, Docker and the pinned local Home Assistant 2026.11.1 image. Both runners build a Hub ZIP unless you pass `-HubZip <path>`. The Dashboard runner reads the local SONOFF module by default. Pass `-ExtensionsZip <path>` to use the same module from a trusted ZIP. Each runner uses a disposable container and a private volume.

Python test data and assertions are mainly in [`tests/support/`](../tests/support) and [`tests/unit/`](../tests/unit). Isolated Home Assistant scripts and fixtures are in [`tests/ha/`](../tests/ha). Record panel simulation, isolated Home Assistant acceptance, and real-device trials separately.

## Extension checks

The catalog contract is in [`custom_components/sonoff_device_hub/catalog/`](../custom_components/sonoff_device_hub/catalog). Coverage thresholds and Python test requirements are in [`config/testing/`](../config/testing).

Package the working-tree catalog from the repository root.

```sh
python -m pip install -r config/testing/requirements.txt
python -m tools.package.package_extensions
```

This command reads the working tree and does not publish a Hub catalog. Hub packaging converts the working tree into `bundled/extensions.zip`. Ordinary Hub installs read that archive. Developer mode can load the same archive format from Local ZIP.

Hub releases publish the catalog with the integration.

Blueprint coverage, Dashboard coverage, and catalog tests run from the repository root. The commands are in [Contributing](../CONTRIBUTING.md).

## GitHub development and pull requests

Create a personal branch from GitHub `master` and open a pull request targeting `master`. Forks use the same pull request path. Branch pushes and pull requests run GitHub Actions CI. The suite includes release safeguards, Hub Python tests, panel checks, Blueprint tests and coverage, Dashboard coverage, and Catalog tests. Tests must pass before merging.

Coverage jobs compare against the pull request base SHA or the previous push tip. Without a baseline, they run with overall coverage only.

After CI completes on a pull request, the PR bot updates one review comment with the Blueprint coverage report, the Dashboard coverage report, and a Local ZIP link when a package was built. The comment job runs from the default branch and does not execute pull request code. First-time fork contributors still need a maintainer to approve the workflow run.

`PR_PACKAGE_ALL` in [`.github/workflows/ci.yml`](../.github/workflows/ci.yml) is `"true"` during the early rollout, so every pull request publishes a Local ZIP. Set it to `"false"` or comment the switch out later. With the switch off or absent, CI packages only when every changed path is under `extensions/`. The ZIP keeps the local package name with the UTC build time, such as `sonoff-extensions-local-20261218T073042Z.zip`. Download the ZIP from the bot comment or the `extensions-package` artifact. Enable Hub developer mode and upload it from Catalog source. Artifact download requires a signed-in GitHub account with read access.

Before opening a pull request, test the exact source SHA in an isolated HA instance. Fill in the [pull request template](../.github/pull_request_template.md) with the test source, observations and SHA. Record a local test when no test URL exists. Do not include credentials. The reviewer must match the current source SHA to the evidence and the CI commit. Repeat testing and approval after changes or a rebase.

Maintainers should protect `master`, restrict direct pushes, disable force pushes, restrict merges to designated maintainers, and require successful CI. Require owner approval and dismiss stale approvals after pushes where available. Otherwise the designated maintainer must check and record approval before merging. Recheck the new master CI and notify the owner on failure.

## CI and publication checks

CI runs TypeScript, Oxlint, a panel build, Playwright Chromium, and the full Hub Python suite in a pinned Home Assistant image with networking disabled. The release safeguards, Blueprint tests and coverage, Dashboard coverage, and Catalog tests also run. Pull request CI uploads coverage reports and, when packaging is enabled for that diff, an extensions Local ZIP.

For a manual Hub rebuild, select `master` in **Accept Hub package** and enter the full 40-character SHA of its current tip. The latest CI run for that SHA on master must have succeeded on a push or manual dispatch. Missing, pending, failed or unreadable results block the rebuild. Run **CI** on master first if needed.

Hub releases use their own queue. The accepted package includes `bundled/extensions.zip`.
