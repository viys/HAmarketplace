# Contributing to extensions

English · [简体中文](docs/zh-CN/CONTRIBUTING.zh-CN.md)

Include the extension definition, device references, and relevant tests in the same change.

## Add a device or matching rule

1. Add [`extensions/devices/<device-id>.yaml`](extensions/devices) and set `model` and `integrations`. The filename without `.yaml` is the device ID.
2. Check the device identifiers recorded in Home Assistant. The default rules match the `SONOFF` manufacturer. ZHA uses `model`, and Zigbee2MQTT uses `model_id` under the `mqtt` integration. For exceptions, define `match_rules` according to the shared schema.
3. Put Blueprint bindings in `blueprints`, one Quirk source in `quirks`, and card bindings in `dashboard`. A device file can omit those fields when you are only adding a model.
4. If user-facing compatibility changes, describe the affected models, integrations, and verified prerequisites in the pull request.

Use a string such as `model: TEST-A` or a list such as `model: [TEST-A, TEST-B]`. Group models only when they share the artwork, integrations and extensions. Supported shows one product and searches every model. The product title uses one model, and details can list the rest. My Devices keeps the actual model of each physical device.

Generated catalogs and local ZIPs always store `devices[].model` as a nonempty list of unique strings. Each default rule targets one model on one integration. The limit is 20 rules per product. Explicit rules for a group must cover every model on each platform. A shared Quirk must register every ZHA model.

### Optional product artwork

Place a static PNG up to 1 MiB and 2048 × 2048 pixels in `extensions/devices/images/`. Use lowercase letters, digits, underscores and hyphens in the basename, starting with a letter or digit. Set `image: images/trv-zbl.png` in the device file. Share one path across models with the same artwork. Omit the field for a placeholder. Use a new filename for changed artwork because the panel keeps decoded images until the browser page reloads.

The initial artwork comes from Zigbee2MQTT at `https://www.zigbee2mqtt.io/images/devices/<MODEL>.png`, for example [TRV-ZBL](https://www.zigbee2mqtt.io/images/devices/TRV-ZBL.png). The single-channel valve group uses `swv-zf.png` from SWV-ZFE. Only use shared artwork after checking the models.

## Add or update a Blueprint

1. Put the automation YAML in [`extensions/blueprints/automation/sonoff/`](extensions/blueprints/automation/sonoff). Use the filename without `.yaml` as the Blueprint ID. Put a single `version: X.Y.Z` line in `blueprint.description`, in its own paragraph, and update the version when the Blueprint changes.
2. Describe the roles and required devices or entities in the YAML, and declare the minimum Home Assistant version.
3. Map the ID to the supported integrations for each device under `blueprints`. For example, use `trv_target_temperature_link_tp_wgzba: [zha, mqtt]` for TP-WGZBA and `trv_target_temperature_link_tp_wgzba: [zha]` for TRV-ZBL. Check selector warnings against the actual automation. Add or update the matching `test_<filename>.py` in [`extensions/blueprints/tests/`](extensions/blueprints/tests). Cover supported integrations, input validation, and any state transitions or timing affected by the change.

Hub packaging includes each Blueprint in the bundled extensions ZIP. Hub publishes that YAML to the instance `/local/sonoff_device_hub/blueprints/<id>.yaml` address. Home Assistant fetches the stored `/local/` address again when updating. Raise the Blueprint version when the YAML logic changes.

## Register or update a ZHA Quirk

1. In the device file's `quirks` mapping, set `repository`, `file`, the full 40-character `commit`, and a SemVer `version`. Use either `pr` or `branch` to identify the source of the commit. The Quirk ID defaults to `<device-id>-quirk`; set `id` when it differs, as with `swv1c-quirk`.
2. Confirm that the upstream script explicitly registers the ZHA manufacturer and model for every referenced device, including when several models share one Quirk. If two devices share a Quirk, repeat the same source and ID.
3. Record the upstream change and raise `version` when the published script changes. Hub packaging includes `quirks/<id>/quirk.py` and keeps the version in the catalog. Packaging copies the pinned script into the ZIP. Hub installs that packaged script.

## Add or update a Dashboard card

| Source | How to register it |
| --- | --- |
| Official SONOFF card | Put the JavaScript file in [`extensions/dashboard/sonoff/`](extensions/dashboard/sonoff). Put `@name` and `@version` in one leading `/** … */` block. `@description` is optional. Declare the card on each device as `dashboard: { <id>: [platforms] }`. |

Dashboard cards are official SONOFF modules only. Local card platforms must be nonempty and stay inside the device platforms. The same local card on two devices must use the same platform list. Hub rejects a catalog whose Dashboard download path is not the packaged module.

Hub packaging includes an official SONOFF module at `dashboard/sonoff/<file>.js` inside the bundled ZIP. Raise `@version` when the module changes.

For each official SONOFF module, add or update a dedicated Node test named `<stem>.test.mjs` under [`extensions/dashboard/tests/`](extensions/dashboard/tests). Shared checks belong in `extensions/dashboard/tests/common/`. The Dashboard suite looks up each local module and dedicated test, and fails when a module or dedicated test is missing or extra.

## Validate before submitting

Run the following commands from the repository root.

```sh
python -m pip install -r config/testing/requirements.txt
python -m tools.blueprints.run_coverage
npm ci --prefix extensions/dashboard
node tools/dashboard/run_coverage.mjs
python -B -m unittest discover -s tools/catalog/tests
python -B -m unittest discover -s tools/pr_bot/tests -t .
```

GitHub pull requests also publish a downloadable Local ZIP when packaging is enabled. See the [development guide](docs/development.md#github-development-and-pull-requests).
