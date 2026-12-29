import { panelPath } from "./panel.mjs";

/** Load three independently discoverable extensions on a single device. */
export async function loadDiscoveryPanel(page, preview = false) {
  await page.route("http://127.0.0.1:18123/**", (route) => route.fulfill({
    contentType: "text/html", body: "<sonoff-device-hub></sonoff-device-hub>",
  }));
  await page.goto("http://127.0.0.1:18123/sonoff-device-hub");
  await page.addScriptTag({ path: panelPath, type: "module" });
  await page.evaluate((preview) => {
    const state = window.discovery = { preview, received: [], quirkRequests: [], delay: true, failCard: true, unread: [
      { type: "blueprint", id: "average" }, { type: "zha_quirk", id: "valve" },
      { type: "dashboard_card", id: "schedule" },
    ] };
    const device = { id: "a", name: "Bedroom", model: "TEST-VALVE", integration: "zha", state: "compatible",
      reasons: ["supported"], compatible_count: 3, update_available: true };
    const pageInfo = { next_cursor: null, inventory_revision: "devices", catalog_revision: 1 };
    document.querySelector("sonoff-device-hub").hass = {
      connection: Object.assign(new EventTarget(), { connected: true }),
      callWS: async (msg) => {
        switch (msg.type) {

          case "sonoff_device_hub/get_catalog_source":
            return { mode: "bundled", developer: true, allow_install: !state.preview };
          case "sonoff_device_hub/list_blueprint_installations":
            return { items: [{ extension_id: "average", imported: true }] };
          case "sonoff_device_hub/compare_extension_updates": return { compared: true, update_revision: 0 };
          case "sonoff_device_hub/get_overview":
            state.listReads = (state.listReads ?? 0) + 1;
            return { ...pageInfo, update_revision: 0, catalog: { revision: 1, freshness: "fresh", local_preview: state.preview, source_mode: "bundled", developer: true, outcome: "updated", last_checked_at: null, generated_at: null, safe_error: null }, items: [
              { ...device, ...(state.unread.length && { new_extensions: state.unread, discovery_token: "a".repeat(64) }) },
              { ...device, id: "b", name: "Hall", integration: "mqtt", compatible_count: 2, update_available: false },
            ] };
          case "sonoff_device_hub/list_extensions":
            if (msg.device_id && state.delay) await new Promise((resolve) => { state.resume = resolve; });
            return { ...pageInfo, items: [{ id: "average", name: "Average temperature", models: ["TEST-VALVE"],
              publisher: "SONOFF", repository: "repo", test_only: false, selection: { version: null, state: "available" } }] };
          case "sonoff_device_hub/get_blueprint_lifecycle":
            if (state.pauseStatus) await new Promise(resolve => { state.resumeStatus = resolve; });
            if (state.failBlueprint) throw Error("Unavailable");
            return { imported: false, path: null, source_url: "https://example.test/a.yaml", remove_in_settings: false,
              installed_version: null, available_version: "1.0.0", update_available: false };
          case "sonoff_device_hub/get_quirk":
            state.quirkRequests.push(msg.device_id);
            return { quirk: {
              extension_id: "valve", installed_version: null, available_version: "1.0.0", legacy_installed: false, zha_configured: true,
              update_available: false, device_id: "a", device_model: "TEST-VALVE", state: "idle",
              operation_id: null, pending_action: null,
            } };
          case "sonoff_device_hub/list_dashboard_cards":
            if (state.failCard) throw Error("Unavailable");
            return { entity: null, items: [{ id: "schedule", title: "Schedule", element: "schedule",
              author: "Sonoff", repository: "repo", source: "extensions", state: "available", installed_tag: null,
              candidate_tag: "1.0.0", candidate_digest: null, previous_url: null, resource_url: null,
              owned: false, withdrawn: false }] };
          case "sonoff_device_hub/mark_extensions_seen":
            state.received.push(msg);
            if (state.holdFirst && state.received.length === 1) await new Promise(resolve => { state.release = resolve; });
            if (state.failSeen) throw Error("Unavailable");
            if (state.stale) return { seen: false };
            state.unread = state.unread.filter(item => !msg.extensions.some(
              seen => seen.id === item.id && seen.type === item.type));
            return { seen: true };
          default: return { ...pageInfo, items: [] };
        }
      },
    };
  }, preview);
}

/** Give Chromium an opportunity to deliver intersections after a layout or visibility change. */
export async function waitForIntersections(page) {
  await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
}
