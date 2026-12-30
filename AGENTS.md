# AGENTS.md — Sonoff Device Hub

English · [简体中文](docs/zh-CN/AGENTS.zh-CN.md)

Work from the repository root.

## Documentation languages

Some documents exist in English and in Chinese. The language link at the top of a document is the other copy. When you change either copy, update the other in the same change. Both copies must describe the same behavior, paths, commands, and limits. Do not leave one language behind.

## Repository

- The integration, management panel, device matching, catalog loader, and shared catalog contract live under `custom_components/sonoff_device_hub`. Panel source is `frontend/`. Hub tests are `tests/`.
- Device matching data, automation Blueprints, ZHA Quirk sources, and Dashboard cards live under `extensions/`. Offline tooling lives under `tools/`.
- The catalog `schema_version` is 1. Hub reads the catalog shipped inside the Hub package. Until version 1.0.0, do not keep compatibility with earlier catalog protocols, file layouts, cache shapes, or unpublished snapshots, including drafts of this protocol. Version 1.0.0 and later counts as released.
- Hub ignores catalog fields it does not recognize and still checks the fields it uses. Catalog generation and CI reject unknown fields.
- Hub packaging writes `custom_components/sonoff_device_hub/bundled/extensions.zip`. Ordinary installs use that archive. Local ZIP is available only when `configuration.yaml` sets `sonoff_device_hub: developer: true` or `SONOFF_DEVICE_HUB_DEVELOPER=1`.
- The integration domain stays `sonoff_device_hub`. The display name is Sonoff Device Hub. Manufacturer matching stays `SONOFF`. Hub reads the catalog, Blueprints, Quirks, Dashboard modules, and product images from the active package. Runtime does not download those files from GitHub.
- Keep the README focused on installation, usage, and commands that work with the current checkout.

## Layout

```text
custom_components/sonoff_device_hub/    integration and shared catalog contract
frontend/                               panel source
tests/                                  Hub unit, browser, and isolated HA tests
extensions/devices/<device-id>.yaml
extensions/devices/images/*.png
extensions/blueprints/automation/sonoff/*.yaml
extensions/blueprints/tests/test_<stem>.py
extensions/dashboard/sonoff/<id>.js
extensions/dashboard/tests/<stem>.test.mjs
config/testing/                         coverage thresholds and Python test requirements
tools/catalog/generate_catalog.py
tools/blueprints/
tools/dashboard/run_coverage.mjs
tools/package/package_local.py
```

Each device lives in `extensions/devices/<device-id>.yaml`. A device's `blueprints` mapping uses stable ids. An optional `quirks` mapping holds one source; the Quirk id defaults to `<device-id>-quirk`. A `dashboard` mapping lists official SONOFF card ids with platform lists. Zigbee2MQTT matches `model_id`. ZHA matches `model`.

My Devices, Supported and their detail pages use the optional device field `image: images/<name>.png`. Share a path across models and rename the file when replacing artwork. Hub packaging includes only referenced images at `devices/images/<name>.png`. Hub reads those packaged images privately from the active package. The panel keeps decoded images until the browser page reloads. Image changes do not bump extension versions.

## Dashboard cards

- Define official SONOFF modules as `extensions/dashboard/sonoff/<id>.js`. The file header must contain one `/** … */` block with `@name` and `@version`. `@description` is optional. The generator reads those fields and does not execute the JavaScript.
- Devices declare local cards as `dashboard: { <id>: [platforms] }`. The platform list must be nonempty and stay inside the device platforms. The same local card on two devices must declare the same platforms.
- Dashboard cards are official SONOFF modules only. Do not declare third-party cards. Hub rejects a catalog whose Dashboard download path is not the packaged module.
- Hub reads an official SONOFF module from the active package. Raise `@version` when the module bytes change.
- Cover official SONOFF protocol helpers with Node tests under `extensions/dashboard/tests/`. Keep one dedicated `<stem>.test.mjs` per official module stem. Shared checks live under `extensions/dashboard/tests/common/`. Running the Dashboard suite looks up each local module and each dedicated test's module. Missing modules, unlisted modules, or missing or extra dedicated tests fail the suite.

## Blueprints

Same-version exception: existing Blueprint links can receive corrected platforms if published bytes match. Bump the Blueprint version for logic changes.

Catalog generation and CI check device selectors, including grouped inputs. An explicit exclusion fails the build. Review candidate and uncertain integration warnings against the named input and the actual actions. These warnings never add platforms automatically.

Store automation YAML under `extensions/blueprints/automation/sonoff/`. The filename without `.yaml` is the Blueprint id. Put a single `version: X.Y.Z` line in `blueprint.description`, in its own paragraph, and update it when the Blueprint changes. In each device file's `blueprints` mapping, list supported integrations explicitly. For example, use `trv_target_temperature_link_tp_wgzba: [zha, mqtt]` for TP-WGZBA and `trv_target_temperature_link_tp_wgzba: [zha]` for TRV-ZBL. Omit the mapping for devices without Blueprints. Keep one dedicated test per stem under `extensions/blueprints/tests/`.

The panel passes the existing `source_url` to Home Assistant's native Blueprint import page. Do not add a Hub download proxy, rewrite YAML comments, or replace the user's files. Bundled and Local ZIP catalogs both publish Blueprint YAML to `config/www/sonoff_device_hub/blueprints/<id>.yaml`. The import URL is the instance’s `/local/sonoff_device_hub/blueprints/<id>.yaml` address. Home Assistant serves that file without a sign-in and updates a Blueprint by fetching the stored address again.

Hub locates each installed Blueprint from that entry's import URL in the catalog it is using. It checks only the Blueprints listed there. Home Assistant stores the imported file at `blueprints/automation/<host>/<id>.yaml`, using the host from that `/local/` address.

## Quirks

Record `repository`, `file`, the full 40-character `commit`, either `pr` or `branch`, and a SemVer `version` in the device file's `quirks` mapping. Set `id` only when the Quirk id is not `<device-id>-quirk`. The upstream script must explicitly register the ZHA manufacturer and model for every referenced device, including when several models share one Quirk.

Hub packaging copies `version` and `quirks/<id>/quirk.py` into the catalog. Packaging downloads the pinned script into the ZIP. Hub installs that packaged script and does not fetch the upstream file at runtime. Record the upstream change when updating a source.

Hub reads the installed version from the module filename in the ZHA quirks directory: `sonoff_hub_<id>_<major>_<minor>_<patch>.py`. Hyphens in the id are underscores, and a dot is two underscores. When several modules for one Quirk are present, the installed version is the highest filename SemVer. ZHA inserts each registration at the front of that manufacturer and model list, and a restore or rejoin keeps the first entry whose filter also passes. These scripts set no filter and no firmware bounds, so the highest version is the one the device uses.

## Catalog

Run these commands from the repository root.

```sh
python -m pip install -r config/testing/requirements.txt
python -m tools.package.package_extensions
python -B -m unittest discover -s tools/catalog/tests
```

Local packaging reads the working tree and writes an extensions ZIP with relative paths. This command does not publish a Hub catalog. Hub packaging stores the same archive at `bundled/extensions.zip` inside the Hub ZIP.

Hub releases are the catalog publication channel. Startup reads that archive. Upload a new ZIP from Catalog source to replace a Local ZIP.

Developer Local ZIP uses the same archive format as the bundled package.

## Panel

Hub compares installed Blueprint, Quirk, and Dashboard versions when it loads the catalog, after it installs, updates, or removes one, each time its route is shown, and again when the device list is shown. Showing the route includes returning to it without a browser reload. That comparison reads the installed files against the catalog already in memory and does not fetch the catalog. A device page reads those files itself. The panel displays the device list first and refreshes update badges as needed after the background comparison. Refresh the lists if the catalog switches during comparison, even when available updates stay the same.

Hub pages stay on `/sonoff-device-hub`. Use `?device=<HA device registry ID>`, `?view=supported`, `?model=<catalog entry ID>`, `?view=source` or `?view=cards`. Those keys are mutually exclusive. The title-bar arrow follows the page hierarchy, or the Hub page that opened Catalog source or Manage installed cards. Browser Back and Forward restore the visit order.

The panel and config flow support 18 languages. The panel follows the Home Assistant user language and falls back to English. Keep one JSON file per language with matching keys and placeholders in `frontend/src/locales/`. Config flow translations live in `custom_components/sonoff_device_hub/translations/`. Blueprint names, card titles, model names and device names stay in their original language.

The panel uses Node.js 24. After TypeScript changes, rebuild before browser tests or packaging. `npm --prefix frontend test` discovers `tests/browser/**/*.test.mjs`.

```sh
npm --prefix frontend ci
npm --prefix frontend run typecheck
npm --prefix frontend run lint
npm --prefix frontend run build
python tools/package/package_local.py
```

Vite writes `panel.js` and `THIRD_PARTY_LICENSES.md` to `custom_components/sonoff_device_hub/frontend/`. The local package script writes `dist/<version>/sonoff_device_hub.zip` and `SHA256SUMS.txt`. The ZIP contains the integration and `bundled/extensions.zip`.

## Changes

- Make the smallest change that addresses the root cause. Reuse existing code before adding helpers. Comment new functions and important steps. Check timing, state transitions, concurrency, and timeouts when they apply.
- Preserve licenses, Quirk provenance, Home Assistant authorization checks, user-owned files, and automation references. Keep the last valid catalog when a load fails.
- Use an isolated Home Assistant instance and simulated devices for unattended tests.
- Get explicit approval before a release, a production catalog change, a destructive operation, or a write to a real device.
- When a workflow, publish path, command, or other behavior changes, update the documents that describe it in the same change. Check the README, AGENTS.md, Contributing, the development guide, and the user guide.

## Commits

Use a short imperative Conventional Commit subject:

```text
type: what the change does
```

Keep one concern in each commit. Name the outcome, not the file list. Use only these types:

- `feat`: a new feature
- `fix`: a bug fix
- `docs`: documentation only
- `style`: formatting that does not change the meaning of the code
- `refactor`: neither a bug fix nor a new feature
- `perf`: a performance improvement
- `test`: adding missing tests or correcting existing tests
- `build`: the build system or external dependencies
- `ci`: CI configuration and scripts
- `chore`: other maintenance that does not change product code or tests
- `revert`: reverting an earlier commit

Leave the body empty when the subject already states the outcome. Otherwise leave one blank line, then write complete sentences about the behavior change.

## Tests

- Use fictional models and resource IDs in shared unit, browser and isolated HA tests. Keep sample files under `tests/fixtures/`. Pass device capabilities to shared checks explicitly.
- When checking real resources, derive the expected IDs, bindings, platforms and files from the source manifests and directories. Check for missing, extra and duplicate entries. Fixed counts are appropriate for controlled fixtures and protocol rules only.
- For acceptance tests that need real assets, select a compatible resource from the working-tree catalog or package. Report the missing prerequisite if none qualifies.
- Keep real model names, resource IDs and expected device behavior in dedicated device, Blueprint or Dashboard tests. Adding a resource should not require edits to shared assertions.
- Name tests, fixtures, and runners by behavior. Examples: `test_quirk_config.py`, `test_blueprint_import.py`. A Blueprint test stem matches its YAML stem. A Dashboard test stem matches its official module stem. A reader should be able to tell what a test covers from its name and source.
- When moving tests, keep feature and regression coverage. Update imports, fixture paths, and discovery together. Remove a check only after confirming its behavior was retired or is covered elsewhere.
- Coverage gates are `config/testing/coverage_thresholds.json` and `config/testing/dashboard_coverage_thresholds.json`. Do not lower them.

Local checks from the repository root:

```sh
python -B -m unittest discover -s extensions/blueprints/tests -t extensions/blueprints
python -m tools.blueprints.run_coverage
npm ci --prefix extensions/dashboard
node tools/dashboard/run_coverage.mjs
python -B -m unittest discover -s tests
python -B -m unittest discover -s tools/pr_bot/tests -t .
npm --prefix frontend test
```

Hub Python tests need an environment that can import Home Assistant and ZHA. Browser tests need Playwright Chromium. Both isolated runners require Docker and the pinned local HA image. Run `pwsh -File tests/ha/run-quirk-restart.ps1` for install, update and removal across restarts. Run `pwsh -File tests/ha/run-dashboard-cards.ps1 -Mode storage` and repeat with `-Mode yaml` for Dashboard resources. Both accept `-HubZip` and the Dashboard runner also accepts `-ExtensionsZip` to reuse local builds.

Only Hub uses a release tag. `vX.Y.Z` must point at the current master tip and publishes the package already built for that commit. That package includes the bundled extensions catalog. Run the local checks above when CI has not run.

CI also runs the Hub Python suite in an isolated HA image, the panel type, lint and Chromium checks, and the PR bot comment. Manual acceptance requires the latest successful master CI result for the current tip. Hub releases use their own queue. See [publication checks](docs/development.md#ci-and-publication-checks).
