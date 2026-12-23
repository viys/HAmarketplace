# AGENTS.md — Sonoff Device Hub

English · [简体中文](docs/zh-CN/AGENTS.zh-CN.md)

Work from the repository root.

## Documentation languages

Some documents exist in English and in Chinese. The language link at the top of a document is the other copy. When you change either copy, update the other in the same change. Both copies must describe the same behavior, paths, commands, and limits. Do not leave one language behind.

## Repository

- The integration, management panel, device matching, catalog client, and shared catalog contract live under `custom_components/sonoff_device_hub`. Panel source is `frontend/`. Hub tests are `tests/`.
- Device matching data, automation Blueprints, ZHA Quirk sources, and Dashboard cards live under `extensions/`. Offline tooling lives under `tools/`.
- The catalog `schema_version` is 1. Hub reads one catalog URL. Until version 1.0.0, do not keep compatibility with earlier catalog protocols, file layouts, cache shapes, or unpublished snapshots, including drafts of this protocol. Version 1.0.0 and later counts as released.
- The published catalog URL is `https://viys.github.io/HAmarketplace/catalog.json`. The retired Preview URL is `https://viys.github.io/HAmarketplace/preview/catalog.json`.
- Hosting defaults live in `custom_components/sonoff_device_hub/runtime/const.py`. Change `DEFAULT_HUB_REPOSITORY` and `DEFAULT_EXTENSIONS_REPOSITORY` together. The integration domain stays `sonoff_device_hub`. The display name is Sonoff Device Hub. Manufacturer matching stays `SONOFF`.
- Keep the README focused on installation, usage, and commands that work with the current checkout.

## Layout

```text
custom_components/sonoff_device_hub/    integration and shared catalog contract
frontend/                               panel source
tests/                                  Hub unit, browser, and isolated HA tests
extensions/devices/catalog.yaml
extensions/devices/images/*.png
extensions/blueprints/automation/sonoff/*.yaml
extensions/blueprints/tests/test_<stem>.py
extensions/quirks/catalog.yaml
extensions/dashboard/catalog.yaml
extensions/dashboard/sonoff/<id>.js
extensions/dashboard/tests/<stem>.test.mjs
config/testing/                         coverage thresholds and Python test requirements
tools/catalog/generate_catalog.py
tools/blueprints/
tools/dashboard/run_coverage.mjs
tools/package/package_local.py
```

A device's `blueprints` mapping and its `quirks` and `dashboard` lists use stable ids. Cards declare `integrations`. Zigbee2MQTT matches `model_id`. ZHA matches `model`.

My Devices, Supported and their detail pages use the optional device field `image: images/<name>.png`. Share a path across models and rename the file when replacing artwork. Production serves `devices/images/<name>.png`, preview links to raw master, and Local ZIP includes only referenced images. Hub caches by source and URL in private storage. Image changes do not bump extension versions.

## Dashboard cards

- Define third-party sources under `upstream` in `extensions/dashboard/catalog.yaml`. The generator records the current stable Release asset selected for Hub.
- Define official SONOFF modules under `sonoff` and set a SemVer `version` on the entry. The JavaScript file does not carry a version. These entries need no license field.
- Devices list card ids. Optional fields are `element` and `asset`. Rare blocklists are `blocked_tags` and `blocked_sha256`.
- An upstream card must come from a stable GitHub Release that contains the JavaScript asset. Branch and commit distribution is not supported. The default asset name is `<id>.js`; set `asset` when the filename differs. Third-party cards keep their GitHub Release URLs.
- Production serves an official SONOFF module from a fixed Pages path. Preview uses the raw `master` URL and does not copy the file. The addresses and the same-version check are defined under Catalog.
- Cover official SONOFF protocol helpers with Node tests under `extensions/dashboard/tests/`. Keep one dedicated `<stem>.test.mjs` per official module stem. Shared checks live under `extensions/dashboard/tests/common/`. Running the Dashboard suite looks up each catalog card's module and each dedicated test's module. Missing modules, unlisted modules, or missing or extra dedicated tests fail the suite.

## Blueprints

Same-version exception: existing Blueprint links can receive corrected platforms if published bytes match. Bump the Blueprint version for logic changes.

Catalog generation and CI check device selectors, including grouped inputs. An explicit exclusion fails the build. Review candidate and uncertain integration warnings against the named input and the actual actions. These warnings never add platforms automatically.

Store automation YAML under `extensions/blueprints/automation/sonoff/`. The filename without `.yaml` is the Blueprint id. Put a single `version: X.Y.Z` line in `blueprint.description`, in its own paragraph, and update it when the Blueprint changes. In each device's `blueprints` mapping in `extensions/devices/catalog.yaml`, list supported integrations explicitly. For example, use `trv_target_temperature_link_tp_wgzba: [zha, mqtt]` for TP-WGZBA and `trv_target_temperature_link_tp_wgzba: [zha]` for TRV-ZBL. Omit the mapping for devices without Blueprints. Keep one dedicated test per stem under `extensions/blueprints/tests/`.

The panel passes the existing `source_url` to Home Assistant's native Blueprint import page. Do not add a Hub download proxy, rewrite YAML comments, or replace the user's files. The production import URL is a fixed Pages path. The preview import URL is the `master` blob link in this repository, without a commit SHA. Home Assistant updates a Blueprint by fetching that stored address again.

Hub locates each installed Blueprint from that entry's import URL in the catalog it is using. It checks only the Blueprints listed there. A GitHub address is stored at `blueprints/automation/<owner>/<id>.yaml`, using the owner in the address. Any other address, including GitHub Pages, is stored at `blueprints/automation/<host>/<id>.yaml`.

## Quirks

Record `repository`, `file`, the full 40-character `commit`, either `pr` or `branch`, and a SemVer `version` in `extensions/quirks/catalog.yaml`. The upstream script must explicitly register the ZHA manufacturer and model for every referenced device, including when several models share one Quirk.

Local generation copies `version` and the upstream pin URL into the catalog and does not contact GitHub. Production serves the current script at `quirks/<id>/quirk.py`. The version stays in the catalog entry. Preview keeps the upstream pin. Record the upstream change when updating a source.

Hub reads the installed version from the module filename in the ZHA quirks directory: `sonoff_hub_<id>_<major>_<minor>_<patch>.py`. Hyphens in the id are underscores, and a dot is two underscores. When several modules for one Quirk are present, the installed version is the highest filename SemVer. ZHA inserts each registration at the front of that manufacturer and model list, and a restore or rejoin keeps the first entry whose filter also passes. These scripts set no filter and no firmware bounds, so the highest version is the one the device uses.

## Catalog

Run these commands from the repository root. Replace `OWNER/REPO` with the repository the catalog should reference.

```sh
python -m pip install -r config/testing/requirements.txt
python tools/catalog/generate_catalog.py --repository OWNER/REPO --ref master --output build/catalog.json
python -B -m unittest discover -s tools/catalog/tests
```

Local generation reads the working tree. When GitHub cannot be reached, third-party card entries stay in the catalog and their download URL and version stay empty. This command does not publish Pages files. Its Blueprint and official SONOFF Dashboard links use the repository ref, and its Quirk links use the upstream pin.

Production and preview publish different addresses. The version stays in the catalog entry and is not part of the path. Production copies the selected files to fixed paths beside `catalog.json`:

- `blueprints/automation/sonoff/<id>.yaml`
- `dashboard/sonoff/<file>.js`
- `quirks/<id>/quirk.py`

Automatic Preview updates are paused. Production deployment and rollback omit Preview. The next deployment removes `preview/catalog.json` from Pages. Preview Blueprint links use `blob/master` in this repository. Preview official SONOFF Dashboard links use the raw file at `master`. Preview Quirk links stay on the upstream pin. Those preview links omit this repository's commit SHA.

Verify new resources on a GitLab branch before merging. After master CI succeeds, Production publishes new IDs and higher numeric versions independently. Equal or lower versions retain their live files, metadata and device links. For an existing Blueprint link, a same-version platform correction is allowed when the source matches the published file. Downgrades generate warnings. Removing a declaration and its references retires the resource and its hosted file. Renaming an ID removes the old one and adds the new one. Upstream cards use the latest valid Release observed during the run. Keep existing entries on network failures or incomparable legacy tags. A valid release can fill an empty entry. If the published tag is listed in `blocked_tags` and no upgrade is available, clear its version and download URL while retaining device links. Check the publication log for each decision.

## Panel

Hub compares installed Blueprint, Quirk, and Dashboard versions when it loads or refreshes the catalog, after it installs, updates, or removes one, each time its route is shown, and again when the device list is shown. Showing the route includes returning to it without a browser reload. That comparison reads the installed files against the catalog already in memory and does not fetch the catalog. A device page reads those files itself.

The panel uses Node.js 24. After TypeScript changes, rebuild before browser tests or packaging.

```sh
npm --prefix frontend ci
npm --prefix frontend run typecheck
npm --prefix frontend run lint
npm --prefix frontend run build
python tools/package/package_local.py
```

Vite writes `panel.js` and `THIRD_PARTY_LICENSES.md` to `custom_components/sonoff_device_hub/frontend/`. The local package script writes `dist/<version>/sonoff_device_hub.zip` and `SHA256SUMS.txt`. The ZIP contains the integration, not the `extensions/` sources.

## Changes

- Make the smallest change that addresses the root cause. Reuse existing code before adding helpers. Comment new functions and important steps. Check timing, state transitions, concurrency, and timeouts when they apply.
- Preserve licenses, Quirk provenance, Home Assistant authorization checks, user-owned files, and automation references. Keep the last valid catalog when refresh fails.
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
- For acceptance tests that need real assets, select a compatible resource from the source catalog or package. Report the missing prerequisite if none qualifies.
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
npm --prefix frontend test
```

Hub Python tests need an environment that can import Home Assistant and ZHA. Browser tests need Playwright Chromium. Both isolated runners require Docker and the pinned local HA image. Run `pwsh -File tests/ha/run-quirk-restart.ps1` for install, update and removal across restarts. Run `pwsh -File tests/ha/run-dashboard-cards.ps1 -Mode storage` and repeat with `-Mode yaml` for Dashboard resources. Both accept `-HubZip` and the Dashboard runner also accepts `-ExtensionsZip` to reuse local builds.

Only Hub uses a release tag. `vX.Y.Z` must point at the current master tip and publishes the package already built for that commit. Pages verifies each deployment and can restore the previous snapshot. See Catalog for resource selection. Run the local checks above when CI has not run.

CI also runs the Hub Python suite in an isolated HA image and the panel type, lint and Chromium checks. Manual acceptance requires the latest successful master CI result for the current tip. Pages and Hub releases use separate queues. Verify restores and keep the failed run visible. See [publication checks](docs/development.md#ci-and-publication-checks).

Pages backs up the live Production catalog and its hosted files before deployment. Skip stale production SHAs. Only repeated live mismatches or missing files trigger automatic rollback. Report runner and network failures without changing the deployed site.
