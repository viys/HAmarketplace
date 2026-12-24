# Sonoff Device Hub user guide

English · [简体中文](zh-CN/user-guide.zh-CN.md)

Install the integration from the [README](../README.md), then open **Sonoff Device Hub** from the sidebar with a Home Assistant administrator account. Catalog sources and how they are maintained are described under [extensions](../README.md#extensions).

## Find devices and extensions

- **My Devices** shows SONOFF devices with at least one matching extension. Combine search with **All**, **Updates** or **New** and an integration filter. Counts refer to devices. A device can appear in both **Updates** and **New**. Only ZHA devices include Quirks in their details and counts. Select **View in Home Assistant** on a device to open its native settings.
- **Supported** has its own search. The summary counts matching models and models with updates. **In home** counts local matches. Refreshing a model keeps its details open if the same model ID is still available. If it disappears, the Hub returns to the filtered grid.

Details group applicable extensions under **Recommended Automations**, **Device Enhancements** and **Dashboard Cards**. In **Preview mode**, installation and updates are disabled. Review the source in **Catalog source** before allowing installation.

**New** tracks newly available extensions by model and integration. The first catalog sets a baseline. A first switch to another source compares it with the previous catalog. Returning to a known source uses that source's history. Version changes alone do not create a **NEW** badge.

On a device detail page, a badge counts as read when at least half of it is visible. The badge stays on that page until you leave. The list updates on return. Devices of the same model and integration share read status for that extension. Each administrator has separate read status, saved across Home Assistant restarts. Browsing **Supported** does not mark anything as read.

A Zigbee2MQTT device whose model has only ZHA Quirks still counts as **In home** under **Supported**. If you expected other extensions, check the model, manufacturer, and integration in Home Assistant, then choose **Refresh catalog** in the Hub menu. Each extension may also require a specific entity or device capability.

**My Devices** and **Supported** show the same product images in their lists and detail pages. Hub fetches available pictures from the selected catalog and caches them in Home Assistant across restarts. Models sharing an image reuse the same download. Local ZIP images work offline. The cube icon appears while a picture is loading or unavailable. You can still open the model and manage its extensions.

## Extension notifications

Hub checks the official catalog at startup and every 24 hours. Home Assistant shows one notification for devices in **My Devices**, counting each extension once across compatible devices. **Updates** covers installed Blueprints, Dashboard cards and ZHA Quirks. **New** covers newly available Blueprints and Dashboard cards only. The first check skips historical additions.

Dismiss the notification to silence those additions and versions. Each administrator keeps their own **New** badges in the panel.

## Import a Blueprint and create an automation

1. In **Recommended Automations** on the device or model details, find the template and select **Import**. The Hub opens Home Assistant's Blueprint import page and fills in the source address.
2. After import, select the linked Blueprint name in the Hub. Home Assistant opens **Settings → Automations & Scenes → Blueprints**. Choose the matching Blueprint to create an automation. If the list is unfiltered, use the search hint. If the Hub shows **Status unavailable**, use **Retry** on that row.
3. Select the devices and entities described by the template and save the automation. Confirm the required roles and prerequisites first. For example, the TP-WGZBA door and window link needs ZHA and a Quirk that supports an external contact.

When **Update** appears, the Hub opens Home Assistant's import page again and you confirm the overwrite. If you select **Delete** in the Hub while an automation still references the Blueprint, the Hub blocks the deletion. Remove or update those automations in Home Assistant before deleting the Blueprint.

## Manage a ZHA Quirk

1. Open a matched ZHA device, or open a model under **Supported** that has the Quirk.
2. Under **Device Enhancements**, select **Install**, **Update**, or **Uninstall**, and confirm the prompt. A Quirk applies by matched model, so devices of the same model may share it.
3. If the Hub says it wrote the custom Quirk path into `configuration.yaml`, restart Home Assistant, then return to the Hub and select **Install**. If it cannot write the configuration, check the existing `zha:` configuration and `custom_quirks_path`, add the path for the current Home Assistant configuration layout, and restart.
4. Restart Home Assistant after an installation, update or removal changes the Quirk file. Refreshing the catalog keeps the reminder visible until you leave this detail view. Check the resulting entities in ZHA. Follow any backup or conflict prompt for an existing Quirk.

## Install a Dashboard card

1. Under **Dashboard Cards** on the device or model details, select a card and select **Install**. Whether the button is available depends on the current catalog source, the downloadable asset, and any resource that already exists.
2. Register the resource.
   - **UI-managed resources**: the Hub registers a Dashboard resource for each card it manages. If the page says the card is managed externally, check the existing entry in Home Assistant's Dashboard resource settings.
   - **YAML-managed resources**: add the module to `lovelace.resources` with the URL shown by the Hub, set `type: module`, reload Dashboard resources, and select **Retry**. When updating, remove the old URL and add the new URL as prompted.
3. Refresh the browser, open the editor for the target Dashboard, add the card, and select the device or entity the card requires.

When a card shows **Update**, start the update from the device or model details and complete the switch for the current resource mode. Before uninstalling, remove Dashboard cards that use the module, then select **Uninstall** in the Hub. For a YAML-managed resource, remove it as prompted and reload. **More actions → Manage installed cards** can manage cards installed by the Hub after the device is removed.

Check that the entities required by the card are available in Home Assistant.

## Refresh or switch the catalog

Hub disables **Refresh catalog** while an extension change is in progress. During a refresh, wait for it to finish before changing extensions. Allow 10 seconds between manual refreshes of an online catalog. If you try again too soon, Hub asks you to wait and keeps the last catalog status.

Choose a source under **More actions → Catalog source**.

| Source | How to use it |
| --- | --- |
| **Official** | Use the default published catalog. Select **Refresh catalog** to check again. |
| **Custom URL** | Use a public HTTPS catalog URL. This suits a test catalog that Home Assistant can reach. |
| **Paste JSON** | Paste generated catalog content to preview it. Paste new content here to update that preview. |
| **Local ZIP** | Upload an Extensions ZIP built from the working tree. To refresh the catalog, upload a new ZIP in **Catalog source**. |

Save Official, Custom URL, or Paste JSON with **Validate and save**. To install extensions from a custom URL or pasted catalog, save and review the content first, then open the settings, select **Allow installation from this source**, and save. Confirm again after changing the source, URL, or pasted content. Those catalogs still need Home Assistant to reach each extension address. A pasted catalog that contains package file paths is rejected; upload that file with **Local ZIP**.

**Allow Fake-IP DNS** is off by default. Enable it under **Custom URL** only if you trust a proxy that resolves domains to `198.18.0.0/15`. It applies to the catalog, Quirk downloads and Dashboard cards fetched by Hub. It does not change official, pasted or ZIP sources, Home Assistant’s native blueprint importer, or the checks for other private addresses. Changing this setting requires a fresh validation and installation approval.

Hub keeps the last activated ZIP when switching away. After a replacement, it clears older managed archives after a short recovery window. If another administrator replaces the saved ZIP, reopen the source settings before activating it.

For **Local ZIP**, choose the ZIP and read the preview. It shows the package build time in UTC, the resource counts, and the warning that blueprint YAML becomes public and that Python and JavaScript can run after installation. **Activate package** only switches the catalog. It does not install extensions. The panel then shows that build time and a separate import time, also in UTC. Times are not used to decide which package is active.

For Blueprints, Quirks and Dashboard cards, **Update** appears only when the ZIP offers a newer version. Replacing a ZIP with the same extension versions does not add **Update** or **Reinstall** buttons. To reload a same-version Blueprint, use **Re-import** in Home Assistant’s Blueprint settings while the intended ZIP is active.

Quirk installation asks you to restart Home Assistant so ZHA loads the file. Blueprint import opens Home Assistant’s own import dialog. If the dialog was already open, close it and open it again after a package replacement so the preview matches the current YAML.

If activation says the static files cannot be read, restart Home Assistant after `www` is created and upload the ZIP again. A failed upload or a failed replacement leaves the previous usable package in place. If the saved package is missing after a restart, the panel says so and still lets you upload again or choose another source. Switching away from **Local ZIP** removes the public blueprint copies. Files already installed in Home Assistant stay. The old local import links stop working.

## Diagnose common problems

| What you see | Check first |
| --- | --- |
| The sidebar entry is missing | Confirm the integration is installed and added, use an administrator account, then refresh the browser. |
| A device is listed but an extension is missing | Check the integration, the extension prerequisites, the selected catalog, and when that catalog was updated. |
| Catalog refresh fails | When a validated catalog is available, the Hub keeps showing it. If none is available yet, the Hub says so. At startup, Hub retries for a short time if the catalog cannot be reached. Check that Home Assistant can reach the catalog source, then try again. |
| Install or Update is unavailable | Check whether this is a catalog preview, whether a downloadable asset exists, whether an external entry already manages the card, and whether the page says the catalog is stale or there is a conflict. |

To record a problem, select **Download diagnostics** under **More actions** and save the diagnostics JSON. When you report it, include the Home Assistant and Hub versions, the model, the integration, the steps, and the message on the page.
