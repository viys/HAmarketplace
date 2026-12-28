# Sonoff Device Hub

English · [简体中文](docs/zh-CN/README.zh-CN.md)

Sonoff Device Hub is a Home Assistant integration for finding compatible automation Blueprints, ZHA Quirks, and Dashboard cards for SONOFF devices connected through ZHA or Zigbee2MQTT. The panel and setup flow follow your Home Assistant language and support English, German, Italian, French, Spanish, Brazilian Portuguese and Simplified Chinese. Use **My Devices** to view your matched devices and **Supported Devices** to browse models from the active catalog.

**My Devices** filters Blueprints by the selected device’s integration. **Supported Devices** lists all Blueprints for a model with ZHA or Z2M (Zigbee2MQTT) labels. Check the Blueprint description for other devices the automation needs.

## Requirements

- Home Assistant **2026.11.0** or later, as declared in [`hacs.json`](hacs.json).
- A Home Assistant administrator account to open and manage the Hub.
- Connect a device to Home Assistant through ZHA or Zigbee2MQTT. **My Devices** lists it when at least one extension in the active catalog matches its model and integration.

## Install through Marketplace

[![Open Sonoff Device Hub in Home Assistant](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=viys&repository=HAmarketplace&category=integration)

Open the repository in your Home Assistant using the button above. Follow the prompts to add the repository, then continue at step 3. To add the repository manually, start at step 1.

1. In Home Assistant, open **Settings → Marketplace** and select **Add from link**. Connect your GitHub account if prompted.
2. In the **Add from a GitHub link** dialog, paste the [Sonoff Device Hub repository URL](https://github.com/viys/HAmarketplace) and select **Add**.
3. Open **Sonoff Device Hub** in Marketplace and select **Install**. Restart Home Assistant if prompted.
4. Complete the integration setup. If setup does not open automatically, go to **Settings → Devices & Services → Add Integration** and search for **Sonoff Device Hub**. Then open it from the sidebar.

## Install from a ZIP

1. Open GitHub Releases, choose a version, and download `sonoff_device_hub.zip` from **Assets**. [GitHub Releases](https://github.com/viys/HAmarketplace/releases)
2. Extract the ZIP contents into `custom_components/sonoff_device_hub/` under your Home Assistant configuration directory. The integration manifest should be at `custom_components/sonoff_device_hub/manifest.json`, and the bundled catalog should be at `custom_components/sonoff_device_hub/bundled/extensions.zip`.
3. Restart Home Assistant. Go to **Settings → Devices & Services → Add Integration**, search for **Sonoff Device Hub**, and add it.
4. Open **Sonoff Device Hub** in the sidebar.

### Other distribution channels

| Channel | Verification |
| --- | --- |
| HACS | ZIP metadata is present. Installation through HACS and default listing status are unverified. |
| Marketplace | Installation through **Add from link** and official listing status are unverified. |

## extensions

[`extensions/`](extensions/) holds the device matching rules, product images, automation blueprints, ZHA Quirk sources, and Dashboard cards. See [Contributing](CONTRIBUTING.md).

## Use the Hub

- [User guide](docs/user-guide.md) · Find devices, manage extensions, and download diagnostics. The Hub uses the catalog shipped with the installed Hub version.

## Development

See the [development guide](docs/development.md) for local builds, tests, and catalog checks. The [test index](tests/README.md) lists the Hub test entry points. Extension checks are in [Contributing](CONTRIBUTING.md).

## License

[Apache License 2.0](LICENSE).
