# Sonoff Device Hub user guide

English · [简体中文](zh-CN/user-guide.zh-CN.md)

Install the integration from the [README](../README.md), then open **Sonoff Device Hub** from the sidebar with a Home Assistant administrator account. The panel and setup flow follow your Home Assistant language. The labels below are the English interface. Ordinary installs use the catalog shipped with the installed Hub version.

## Languages

The panel, setup flow and extension notifications follow your Home Assistant language. Unmatched languages fall back to English.

The panel and notifications use Simplified Chinese for `zh-CN`, `zh-SG` and `zh-MY`, and Traditional Chinese for `zh-TW`, `zh-HK`, `zh-MO` and `zh`. An explicit `zh-Hans` or `zh-Hant` script takes precedence over the region.

## Find devices and extensions

- **My Devices** shows SONOFF devices with at least one matching extension. Combine search with **All**, **Updates** or **New** and an integration filter. Counts refer to devices. A device can appear in both **Updates** and **New**. Only ZHA devices include Quirks in their details and counts. Select **View in Home Assistant** on a device to open its native settings. The title-bar arrow returns to **My Devices**. Browser Back and Forward follow the pages you opened.
- **Supported Devices** has its own search. The summary counts matching models and models with updates. **In home** counts local matches. A grouped product shows one model and a count of the others. Search can match any model in the group, and that matching model becomes the title. Model details start collapsed; **Show all models** lists every model in the group. If Hub reloads and the same model ID is still available, its details stay open. If it disappears, the Hub returns to the filtered grid. The title-bar arrow on a model returns to **Supported Devices**.

The device list opens with the last known results. An ellipsis next to **Updates** means Hub is checking installed versions in the background. You can search and open devices while it checks. Counts and badges refresh automatically. The list also refreshes if another administrator switches catalogs during the check.

Details group applicable extensions under **Recommended Automations**, **Device Enhancements** and **Dashboard Cards**. In **Preview mode**, installation and updates are disabled.

**New** tracks newly available extensions by model and integration. The first catalog sets a baseline. A first switch to another source compares it with the previous catalog. Returning to a known source uses that source's history. Version changes alone do not create a **NEW** badge.

On a device detail page, a badge counts as read when at least half of it is visible. The badge stays on that page until you leave. The list updates on return. Devices of the same model and integration share read status for that extension. Each administrator has separate read status, saved across Home Assistant restarts. Browsing **Supported Devices** does not mark anything as read.

A Zigbee2MQTT device whose model has only ZHA Quirks still counts as **In home** under **Supported Devices**. If you expected other extensions, check the model, manufacturer, and integration in Home Assistant. Each extension may also require a specific entity or device capability.

**My Devices** and **Supported Devices** show the same product images in their lists and detail pages. Hub reads pictures from the active catalog package. The panel keeps decoded pictures until the browser page reloads. Models sharing an image reuse the same file. The cube icon appears while a picture is loading or unavailable. You can still open the model and manage its extensions.

## Extension notifications

Hub loads the active catalog at startup. Home Assistant shows one notification for devices in **My Devices**, counting each extension once across compatible devices. The notification follows the active catalog, including a developer Local ZIP. **Updates** covers installed Blueprints, Dashboard cards and ZHA Quirks. **New** covers newly available Blueprints and Dashboard cards only. The first check skips historical additions. The shared notification uses the Home Assistant instance language, independently of each user's panel language. It uses the same languages as the panel and falls back to English. Changing the language alone does not resend the notification. The next new or updated notification uses the current instance language. Switching between the bundled catalog and a Local ZIP recalculates the notification from that source.

Dismiss the notification to silence those additions and versions. Each administrator keeps their own **New** badges in the panel.

## Import a Blueprint and create an automation

1. In **Recommended Automations** on the device or model details, find the template and select **Import**. The Hub opens Home Assistant's Blueprint import page and fills in the instance `/local/sonoff_device_hub/blueprints/<id>.yaml` address. Home Assistant serves that YAML without a sign-in.
2. After import, select the linked Blueprint name in the Hub. Home Assistant opens **Settings → Automations & Scenes → Blueprints**. Choose the matching Blueprint to create an automation. If the list is unfiltered, use the search hint. If the Hub shows **Status unavailable**, use **Retry** on that row.
3. Select the devices and entities described by the template and save the automation. Confirm the required roles and prerequisites first. For example, the TP-WGZBA door and window link needs ZHA and a Quirk that supports an external contact.

When **Update** appears, the Hub opens Home Assistant's import page again and you confirm the overwrite. If you select **Delete** in the Hub while an automation still references the Blueprint, the Hub blocks the deletion. Remove or update those automations in Home Assistant before deleting the Blueprint.

If Import says the static files cannot be read, restart Home Assistant after `www` is created, then import again.

## Manage a ZHA Quirk

1. Open a matched ZHA device, or open a model under **Supported Devices** that has the Quirk.
2. Under **Device Enhancements**, select **Install**, **Update**, or **Uninstall**, and confirm the prompt. A Quirk applies by matched model, so devices of the same model may share it.
3. If the Hub says it wrote the custom Quirk path into `configuration.yaml`, restart Home Assistant, then return to the Hub and select **Install**. If it cannot write the configuration, check the existing `zha:` configuration and `custom_quirks_path`, add the path for the current Home Assistant configuration layout, and restart.
4. Restart Home Assistant after an installation, update or removal changes the Quirk file. The reminder stays on this detail view until you leave. Check the resulting entities in ZHA. Follow any backup or conflict prompt for an existing Quirk.

## Install a Dashboard card

1. Under **Dashboard Cards** on the device or model details, select a card and select **Install**. Whether the button is available depends on the current catalog source, the downloadable asset, and any resource that already exists.
2. Register the resource.
   - **UI-managed resources**: the Hub registers a Dashboard resource for each card it manages. If the page says the card is managed externally, check the existing entry in Home Assistant's Dashboard resource settings.
   - **YAML-managed resources**: add the module to `lovelace.resources` with the URL shown by the Hub, set `type: module`, reload Dashboard resources, and select **Retry**. When updating, remove the old URL and add the new URL as prompted.
3. Refresh the browser, open the editor for the target Dashboard, add the card, and select the device or entity the card requires.

When a card shows **Update**, start the update from the device or model details and complete the switch for the current resource mode. Before uninstalling, remove Dashboard cards that use the module, then select **Uninstall** in the Hub. For a YAML-managed resource, remove it as prompted and reload. **More actions → Manage installed cards** can manage cards installed by the Hub after the device is removed. The title-bar arrow returns to the Hub page that opened this menu.

Check that the entities required by the card are available in Home Assistant.

## Catalog source

Ordinary installs use the catalog shipped with the installed Hub version. Upgrade the Hub to receive a newer catalog.

Developer mode can open **More actions → Catalog source** for **Local ZIP**. Enable it with `sonoff_device_hub: developer: true` in `configuration.yaml`, or with the environment variable `SONOFF_DEVICE_HUB_DEVELOPER=1`, then restart Home Assistant. Ordinary installs do not show this menu. After a restart, Hub restores the last saved Local ZIP when that source was active. The title-bar arrow returns to the Hub page that opened Catalog source.

For **Local ZIP**, choose the ZIP and read the preview. It shows the package build time in UTC, the resource counts, and the warning that blueprint YAML becomes public and that Python and JavaScript can run after installation. **Activate package** only switches the catalog. It does not install extensions. The panel then shows that build time and a separate import time, also in UTC. Times are not used to decide which package is active. Upload a new ZIP from Catalog source to replace a Local ZIP.

For Blueprints, Quirks and Dashboard cards, **Update** appears only when the active catalog offers a newer version. Replacing a ZIP with the same extension versions does not add **Update** or **Reinstall** buttons. To reload a same-version Blueprint, use **Re-import** in Home Assistant’s Blueprint settings while the intended ZIP is active.

Quirk installation asks you to restart Home Assistant so ZHA loads the file. Blueprint import opens Home Assistant’s own import dialog. If the dialog was already open, close it and open it again after a package replacement so the preview matches the current YAML.

If Local ZIP activation says the static files cannot be read, restart Home Assistant after `www` is created and upload the ZIP again. A failed upload or a failed replacement leaves the previous usable package in place. If the saved package is missing after a restart, the panel says so and still lets you upload again or return to the bundled catalog. Returning to the bundled catalog republishes the bundled Blueprint YAML. Files already installed in Home Assistant stay.

## Diagnose common problems

| What you see | Check first |
| --- | --- |
| The sidebar entry is missing | Confirm the integration is installed and added, use an administrator account, then refresh the browser. |
| A device is listed but an extension is missing | Check the integration, the extension prerequisites, and the active catalog. |
| The Hub cannot load the catalog | Select **Retry**. For the bundled catalog, check that the installed Hub package still contains `bundled/extensions.zip`. For a Local ZIP, upload the ZIP again from Catalog source. |
| Install or Update is unavailable | Check whether this is a catalog preview, whether a downloadable asset exists, whether an external entry already manages the card, and whether the page reports a conflict. |

To record a problem, select **Download diagnostics** under **More actions** and save the diagnostics JSON. When you report it, include the Home Assistant and Hub versions, the model, the integration, the steps, and the message on the page.
