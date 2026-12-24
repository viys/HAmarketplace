# Contributing to extensions

English · [简体中文](docs/zh-CN/CONTRIBUTING.zh-CN.md)

Include the extension definition, device references, and relevant tests in the same change.

## Add a device or matching rule

1. Add a stable device ID to [`extensions/devices/catalog.yaml`](extensions/devices/catalog.yaml) and set `model` and `integrations`.
2. Check the device identifiers recorded in Home Assistant. The default rules match the `SONOFF` manufacturer. ZHA uses `model`, and Zigbee2MQTT uses `model_id` under the `mqtt` integration. For exceptions, define `match_rules` according to the shared schema.
3. Reference existing extension IDs in the device's `blueprints` mapping or the `quirks` and `dashboard` lists. A device entry can omit extension references when you are only adding a model.
4. If user-facing compatibility changes, describe the affected models, integrations, and verified prerequisites in the pull request.

Use a string such as `model: TEST-A` or a list such as `model: [TEST-A, TEST-B]`. Group models only when they share the artwork, integrations and extensions. Supported shows one product and searches every model. My Devices keeps the actual model of each physical device.

Generated catalogs and local ZIPs always store `devices[].model` as a nonempty list of unique strings. Each default rule targets one model on one integration. The limit is 20 rules per product. Explicit rules for a group must cover every model on each platform. A shared Quirk must register every ZHA model.

### Optional product artwork

Place a static PNG up to 1 MiB and 2048 × 2048 pixels in `extensions/devices/images/`. Use lowercase letters, digits, underscores and hyphens in the basename, starting with a letter or digit. Set `image: images/trv-zbl.png` in `extensions/devices/catalog.yaml`. Share one path across models with the same artwork. Omit the field for a placeholder. Use a new filename for changed artwork because Hub caches URLs across restarts.

The initial artwork comes from Zigbee2MQTT at `https://www.zigbee2mqtt.io/images/devices/<MODEL>.png`, for example [TRV-ZBL](https://www.zigbee2mqtt.io/images/devices/TRV-ZBL.png). The single-channel valve group uses `swv-zf.png` from SWV-ZFE. Only use shared artwork after checking the models.

## Add or update a Blueprint

1. Put the automation YAML in [`extensions/blueprints/automation/sonoff/`](extensions/blueprints/automation/sonoff). Use the filename without `.yaml` as the Blueprint ID. Put a single `version: X.Y.Z` line in `blueprint.description`, in its own paragraph, and update the version when the Blueprint changes.
2. Describe the roles and required devices or entities in the YAML, and declare the minimum Home Assistant version.
3. Map the ID to the supported integrations for each device under `blueprints`. For example, use `trv_target_temperature_link_tp_wgzba: [zha, mqtt]` for TP-WGZBA and `trv_target_temperature_link_tp_wgzba: [zha]` for TRV-ZBL. Check selector warnings against the actual automation. Add or update the matching `test_<filename>.py` in [`extensions/blueprints/tests/`](extensions/blueprints/tests). Cover supported integrations, input validation, and any state transitions or timing affected by the change.

Production publishes each Blueprint to one fixed Pages address and does not put the version in that address. Home Assistant fetches the stored address again when updating. Same-version edits leave the production YAML unchanged.

## Register or update a ZHA Quirk

1. In [`extensions/quirks/catalog.yaml`](extensions/quirks/catalog.yaml), set `repository`, `file`, the full 40-character `commit`, and a SemVer `version`. Use either `pr` or `branch` to identify the source of the commit.
2. Add the ID to each applicable device's `quirks` list. Confirm that the upstream script explicitly registers the ZHA manufacturer and model for every referenced device, including when several models share one Quirk.
3. Record the upstream change and raise `version` when the published script changes. Production serves `quirks/<id>/quirk.py` and keeps the version in the catalog. Same-version edits leave the production file unchanged. Local generation writes the upstream pin URL and does not contact GitHub.

## Add or update a Dashboard card

| Source | How to register it |
| --- | --- |
| Official SONOFF card | Put the JavaScript file in [`extensions/dashboard/sonoff/`](extensions/dashboard/sonoff). Add the card metadata, a SemVer `version`, and supported `integrations` under `sonoff` in [`extensions/dashboard/catalog.yaml`](extensions/dashboard/catalog.yaml). |
| Third-party card | Add the `repository`, title, author, license, and `integrations` under `upstream` in `extensions/dashboard/catalog.yaml`. The upstream project must publish a stable GitHub Release with a JavaScript asset. The default asset name is `<id>.js`. Set `asset` if the filename differs. |

Add the card ID to the device's `dashboard` list and use the card's `integrations` to specify supported integrations. For third-party cards, verify the license, Release asset, and entity requirements. Offline generation keeps the card entry and leaves the download URL empty when GitHub cannot be reached. Third-party cards keep their GitHub Release URLs.

Production publishes an official SONOFF module to a fixed `dashboard/sonoff/<file>.js` address. Raise `version` in the dashboard catalog when the module changes. Same-version edits leave the production file unchanged.

For each official SONOFF module, add or update a dedicated Node test named `<stem>.test.mjs` under [`extensions/dashboard/tests/`](extensions/dashboard/tests). Shared checks belong in `extensions/dashboard/tests/common/`. The Dashboard suite looks up the module for each catalog card and dedicated test, and fails when a module or dedicated test is missing or extra.

## Validate before submitting

Run the following commands from the repository root.

```sh
python -m pip install -r config/testing/requirements.txt
python -m tools.blueprints.run_coverage
npm ci --prefix extensions/dashboard
node tools/dashboard/run_coverage.mjs
python -B -m unittest discover -s tools/catalog/tests
```
