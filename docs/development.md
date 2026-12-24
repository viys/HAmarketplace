# Sonoff Device Hub development guide

English · [简体中文](zh-CN/development.zh-CN.md)

The Hub is the Home Assistant integration, management panel, device matching, catalog client, and extension lifecycle. Device matching data, Blueprints, Quirk sources, and Dashboard cards live under `extensions/`. Verify changes in an isolated Home Assistant instance. [Contributing](../CONTRIBUTING.md)

## Local build

Run these commands from the repository root. The frontend uses **Node.js 24** and npm. Local packaging uses Python. Python unit tests need an environment that can import Home Assistant and the ZHA dependencies. Browser tests use Playwright Chromium. [Frontend scripts](../frontend/package.json) · [Test index](../tests/README.md)

### Build the management panel

```sh
npm --prefix frontend ci
npm --prefix frontend run typecheck
npm --prefix frontend run lint
npm --prefix frontend run build
```

The frontend entry is [`frontend/src/panel.ts`](../frontend/src/panel.ts). Vite writes `panel.js` and `THIRD_PARTY_LICENSES.md` to `custom_components/sonoff_device_hub/frontend/`. After TypeScript changes, rebuild before browser tests or packaging. [Vite config](../frontend/vite.config.ts)

### Build a local ZIP

```sh
python tools/package/package_local.py
```

The script builds the panel, reads the version from [`manifest.json`](../custom_components/sonoff_device_hub/manifest.json), and writes `sonoff_device_hub.zip` and `SHA256SUMS.txt` under `dist/<version>/`. If the frontend dependency directory is missing, the script runs `npm ci`. If the lockfile changed, run the install command above first.

Extract the ZIP into `custom_components/sonoff_device_hub/` under an isolated Home Assistant configuration directory, and confirm that it contains `manifest.json` and `frontend/panel.js`. Restart Home Assistant, add the **Sonoff Device Hub** integration, and open the sidebar panel with an administrator account. If the panel fails to load, check the Home Assistant log and the built files in the installed directory first. [Package script](../tools/package/package_local.py) · [Installation](../README.md)

When compiling pinned scripts for publication or ZIP export, the generator uses Hub’s static Quirk checks and rejects a manufacturer/model registered by multiple scripts, including aliases. Keep one owner for every registration.

### Build a local extension source

Run from the repository root. The first command packages all declared resources. For the second, put your edited script at the example path or substitute its path.

```sh
python -m tools.package.package_extensions
python -m tools.package.package_extensions --quirk snzb-02dr2-quirk=build/local-extensions/snzb02dr2.py
python -m tools.package.package_extensions --refresh
python -m tools.package.package_extensions --offline
```

Use the ZIP under `build/local-extensions/` as a Hub source. Keep the integration installer separate. After packaging, all installation files are in the ZIP. Share only resources you can redistribute.

Local packaging caches verified upstream Quirks and third-party Dashboard assets in `.cache/extensions/` (ignored by Git). A normal build downloads only missing, invalid or blocked entries or changed sources. With a complete cache it makes no GitHub requests, even to check for new Dashboard releases. The command prints each pin or release tag and whether it was cached or downloaded. Set `GH_TOKEN` if anonymous GitHub requests are rate limited.

- Use `--refresh` to revalidate pinned Quirks and download the latest allowed stable Dashboard releases. Each successful download replaces its own cache entry. A failed refresh stops packaging.
- Use `--offline` to prohibit network access. Missing or unusable entries stop packaging and identify the resource. Run a normal build online once to populate the cache. The two flags are mutually exclusive.
- Blueprints, SONOFF Dashboard files and explicit `--quirk` overrides always come from the working files. Overrides never replace cached upstream scripts. Preview and production publication do not use this cache.

The ZIP and its companion `catalog.json` contain identical UTF-8 JSON with two-space indentation. The companion file always reflects the latest successful build. Each local generation sets `built_at` in UTC, e.g. `2026-12-18T07:30:42Z` gives `sonoff-extensions-local-20261218T073042Z.zip`. Same-second collisions add `-1`, `-2`, etc. Production and preview each retain their previous timestamp until catalog content changes. Upgrade Hub readers before publishing the field. Older strict readers reject it. New readers accept older catalogs without it.

An administrator installs that ZIP from **More actions → Catalog source → Local ZIP**. The upload is previewed first and does not install extensions. Confirming it publishes only the blueprint YAML to `config/www/sonoff_device_hub/blueprints/<id>.yaml`, which Home Assistant serves at `/local/sonoff_device_hub/blueprints/<id>.yaml` without a sign-in. Quirk and Dashboard files stay in the Hub private directory. The import address is the instance’s internal URL plus that path, for example `http://127.0.0.1:8123/local/sonoff_device_hub/blueprints/door_window_link_tp_wgzba.yaml`. The first time `www` is created, restart Home Assistant and upload the ZIP again if the static file cannot be read. Switching to Official, Custom URL, or Paste JSON removes those public copies. Installed blueprints, quirks, and cards remain. Close any open blueprint import dialog and open it again from the Hub; the old dialog can still show the previous preview. Paste JSON still rejects a catalog whose resource addresses are package-relative paths.

### Supported product images

The optional `devices[].image` string uses a public HTTPS PNG URL for remote and pasted catalogs. Production stages `devices/images/<name>.png` beside the catalog. Preview uses raw `master` under `extensions/devices/images/` and local generation uses the requested ref. Local ZIP uses the exact member path `devices/images/<name>.png` and reads it privately offline. Include each referenced file once. Keep the 32 MiB archive and 128 MiB unpacked limits. See [artwork rules](../CONTRIBUTING.md#optional-product-artwork).

My Devices and Supported share artwork across their lists and detail pages through the admin endpoint `/api/sonoff_device_hub/images/{image_id}`. Hub stores validated PNGs by catalog source and URL in `.storage/sonoff_device_hub.images/`. It limits downloads to three at once, times out after 10 seconds and waits five minutes after failure before retrying on demand. At 50 MiB it evicts unreferenced images first. The panel keeps decoded images in memory until the browser page reloads, including after you leave Hub, and releases an image when the catalog stops referencing it. Never reuse a URL for different content. A change of artwork leaves extension versions and associations untouched. Deploy image-aware Hub readers before enabling images on a live catalog because earlier strict readers reject unknown fields.

## Run tests

| Test | How to run it and what it covers |
| --- | --- |
| Frontend static checks | `npm --prefix frontend run typecheck` and `npm --prefix frontend run lint` check types and lint. |
| Panel browser tests | After the build, run `npm --prefix frontend test`. Playwright Chromium and simulated Home Assistant responses cover the device list, catalog source, and panel actions. |
| Python unit tests | In an environment with Home Assistant and ZHA dependencies, run `python -B -m unittest discover -s tests`. This covers catalog refresh and cache, device matching, Blueprints, Quirks, Dashboard cards, and diagnostics. |
| Isolated HA Quirk acceptance | Run `pwsh -File tests/ha/run-quirk-restart.ps1`. The test on loopback port `18130` checks permissions, confirmation and native ZHA cluster changes after each restart for install, update and uninstall. It uses a simulated device without a radio. |
| Isolated HA Dashboard acceptance | Run `pwsh -File tests/ha/run-dashboard-cards.ps1 -Mode storage` and repeat with `-Mode yaml` on loopback ports `18155` and `18156`. Both test Hub resource management with two simulated devices and one SONOFF module selected from compatible device bindings in the working tree or a trusted `-ExtensionsZip <path>`. Both send damaged module bytes, verify that the original resource still works and retry the update. Storage also checks refresh on the Hub's Supported page. YAML reloads a resource include. The tests do not operate a card's controls. |

Use PowerShell 7, Node.js 24, the frontend dependencies, Playwright Chromium, Docker and the pinned local Home Assistant 2026.11.1 image. Both runners build a Hub ZIP unless you pass `-HubZip <path>`. The Dashboard runner reads the local SONOFF module by default. Pass `-ExtensionsZip <path>` to use the same module from a trusted ZIP. No third-party card download is required. Each runner uses a disposable container and a private volume.

Python test data and assertions are mainly in [`tests/support/`](../tests/support) and [`tests/unit/`](../tests/unit). Isolated Home Assistant scripts and fixtures are in [`tests/ha/`](../tests/ha). Record panel simulation, isolated Home Assistant acceptance, and real-device trials separately.

## Extension checks

The catalog contract is in [`custom_components/sonoff_device_hub/catalog/`](../custom_components/sonoff_device_hub/catalog). Coverage thresholds and Python test requirements are in [`config/testing/`](../config/testing).

Generate a catalog from the repository root. Replace `OWNER/REPO` with the repository the catalog should reference.

```sh
python -m pip install -r config/testing/requirements.txt
python tools/catalog/generate_catalog.py --repository OWNER/REPO --ref master --output build/catalog.json
```

This command reads the working tree and does not publish Pages files. When GitHub cannot be reached, third-party card entries stay in the catalog and their download URL and version stay empty. Blueprint and official SONOFF Dashboard links use the repository ref from the command. Quirk links use the upstream pin. In the Hub, open **More actions → Catalog source → Paste JSON**, paste `build/catalog.json`, and select **Validate and save** to preview device matching. To install from that source, Home Assistant must be able to reach the extension addresses in the catalog.

The production site and the preview site use different addresses. The version stays in the catalog entry and is not part of the path. Production copies selected files beside `catalog.json`: `blueprints/automation/sonoff/<id>.yaml`, `dashboard/sonoff/<file>.js`, and `quirks/<id>/quirk.py`. Home Assistant updates a Blueprint by fetching the address stored at import, so the production address stays fixed. Hub locates the installed copy from that catalog entry: a GitHub address is `blueprints/automation/<owner>/<id>.yaml`, and any other address, including GitHub Pages, is `blueprints/automation/<host>/<id>.yaml`. Automatic Preview updates are paused. Production deployment and rollback omit Preview. The next deployment removes `preview/catalog.json` from Pages. Preview Blueprint links use the `blob/master` link in this repository. Preview official SONOFF Dashboard links use the raw file at `master`. Preview Quirk links stay on the upstream pin. Those preview links do not include this repository's commit SHA. Third-party Dashboard cards keep their own GitHub Release URLs.

Verify new resources on a GitLab branch before merging. After master CI succeeds, Production publishes new IDs and higher numeric versions independently. Equal or lower versions retain their live files, metadata and device links. For an existing Blueprint link, a same-version platform correction is allowed when the source matches the published file. Downgrades generate warnings. Removing a declaration and its references retires the resource and its hosted file. Renaming an ID removes the old one and adds the new one. Upstream cards use the latest valid Release observed during the run. Keep existing entries on network failures or incomparable legacy tags. A valid release can fill an empty entry. If the published tag is listed in `blocked_tags` and no upgrade is available, clear its version and download URL while retaining device links. Check the publication log for each decision.

For the first Pages cutover, back up the complete Production tree, digests and the matching Hub build. Rebuild local ZIPs. Deploy Hub and Catalog together and refresh the cache. Old clients and array-based ZIPs cannot read the new contract. Production converts legacy links only for known models with matching published files. Resolve unknown links or restore the published YAML before retrying. Restore the complete snapshot and matching Hub together on failure. After migration, use mapping-based snapshots for routine rollback.

Blueprint coverage, Dashboard coverage, and catalog tests run from the repository root. The commands are in [Contributing](../CONTRIBUTING.md).

## GitLab development and merge requests

Create a personal branch from GitLab `master`. For branch pushes and MRs targeting `master`, `commit-info` records the commit and generates a child pipeline. A nonempty diff confined to `extensions/` runs Blueprint and Dashboard tests with coverage and Catalog tests. All other changes, including documentation alone, also run Hub Python, frontend and release safeguards. Tests must pass before master sync. GitHub Actions still runs the full suite.

Compare pushes with the previous tip, first branch pushes with the merge base against `master`, and MRs with the GitLab diff base. Without a baseline, run the full suite with overall coverage only. Use a Docker runner accepting untagged jobs on personal and protected branches. It must pull Node, Python and HA images and install test dependencies. No Docker socket is required.

Before opening an MR, test the exact source SHA in an isolated HA instance. Fill in the [MR template](../.gitlab/merge_request_templates/Default.md) with the test source, observations and SHA. Record a local test when no test URL exists. Do not include credentials. The reviewer must match the current source SHA to the evidence and recorded commit. Repeat testing and approval after changes or a rebase.

Maintainers should protect `master`, set direct push to **No one**, disable force pushes, restrict merges to designated maintainers, require successful pipelines, fast-forward merges and mandatory squash. Require owner approval and reset approvals after pushes where available. Otherwise the designated maintainer must check and record approval before merging. YAML alone cannot enforce these settings or evaluate manual test evidence. In a test project, confirm direct push fails, failed checks and stale approvals stop merging, and an approved MR adds one single-parent commit. Recheck the new master pipeline and notify the owner on failure.

### One-way sync to GitHub

Sync is disabled by default. First use an isolated GitHub repository. Protect GitLab `master` and restrict creation of `v*` to release owners. Only tag reviewed commits with trusted CI definitions. A tag uses the configuration in its own commit. Check that the destination permits the sync identity to push master and create tags.

| Protected GitLab CI/CD variable | Environment scope | Value |
| --- | --- | --- |
| `GITHUB_SYNC_REPOSITORY` | `github-sync` | GitHub `owner/repository` without a URL or .git suffix |
| `GITHUB_SYNC_TOKEN` | `github-sync` | Masked token restricted to the target repository with permission to push the intended refs |
| `GITHUB_SYNC_ENABLED` | `*` | Set to `true` last so pipeline rules can read it |

- A protected master push must pass tests before syncing. Only the current tip can fast-forward GitHub master. An identical tip is a no-op. A missing, ahead or divergent destination fails. Pages verification will be added when GitLab Pages goes live.
- Each protected `vX.Y.Z` push runs just the tag job. It sends the original tag object even for an older commit. GitHub handles release validation and publishing. An existing identical tag is skipped. A conflict fails. Never move or delete a tag to retrigger a release.
- Check the sync job's source and destination IDs, then check the corresponding GitHub Actions run separately. Sync success does not certify a release. On failure check the ref history and permissions before retrying. To stop sync, disable the flag, cancel pending sync jobs and revoke the token. No reverse sync occurs.

## CI and publication checks

CI runs TypeScript, Oxlint, a panel build, Playwright Chromium, and the full Hub Python suite in a pinned Home Assistant image with networking disabled. The release safeguards, Blueprint tests and coverage, Dashboard coverage and Catalog tests also run.

To retry Pages, run **CI** on master. For a manual Hub rebuild, select `master` in **Accept Hub package** and enter the full 40-character SHA of its current tip. The latest CI run for that SHA on master must have succeeded on a push or manual dispatch. Missing, pending, failed or unreadable results block the rebuild. Run **CI** on master first if needed.

For an empty site only, set the repository Actions variable `PAGES_INITIALIZE_SHA` to the full current master commit SHA, manually run **CI** on master, then remove the variable. This initializes Production directly. Ordinary pushes and other commits still require the existing site. Never enable initialization to recover a damaged site.

Pages queues Production deployments. Hub releases use a separate queue. Each queue holds up to 100 pending runs. Before building and immediately before deploying each site, compare the CI commit with the current master tip. Skip a stale commit and its verification. An unreadable tip fails the job.

Before deployment, Pages records the live Production catalog, its hosted files and metadata in a private workflow artifact with SHA256 checksums. An incomplete snapshot blocks deployment. The first deployment of a prefix has no previous version to restore.

Live checks retry up to 30 times. Only two consecutive mismatches or missing files at the end of retries authorize recovery. Checkout, dependency, artifact, timeout or server failures leave the deployment in place and fail the job. Inspect the verification logs before retrying. Recovery validates the saved inventory and checksums, restores the saved site without new-only files, and verifies the affected prefix online. The original run stays failed even after a successful restore.
