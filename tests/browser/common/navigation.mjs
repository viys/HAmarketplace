import { panelPath } from "./panel.mjs";

/** Load a Hub fixture that can open both lists, details, cards and catalog source. */
export async function loadNavigationPanel(page, { developer = true, path = "/sonoff-device-hub" } = {}) {
  await page.route("http://127.0.0.1:18123/**", (route) => route.fulfill({
    contentType: "text/html", body: "<style>body{margin:0}</style><sonoff-device-hub></sonoff-device-hub>",
  }));
  await page.goto("http://127.0.0.1:18123" + path);
  await page.addScriptTag({ path: panelPath, type: "module" });
  await page.evaluate((developer) => {
    const devices = Array.from({ length: 12 }, (_, index) => ({
      id: "dev" + index, name: "Device " + index, model: "TEST-NAV", integration: index % 2 ? "mqtt" : "zha",
      state: "compatible", reasons: ["supported"], compatible_count: 1, update_available: index === 0,
    }));
    const model = {
      id: "test-nav", manufacturer: "SONOFF", model: ["TEST-NAV"], integrations: ["zha", "mqtt"],
      blueprint_count: 0, quirk_count: 0, card_count: 0, extension_count: 0,
      matched_count: 1, matched_device_ids: ["dev0"],
    };
    const pageInfo = { next_cursor: null, inventory_revision: "nav", catalog_revision: 1 };
    const state = window.navFixture = { developer, devices, model, delayDetail: false, resumeDetail: null, missingDevice: false };
    document.querySelector("sonoff-device-hub").hass = {
      connection: Object.assign(new EventTarget(), { connected: true }),
      callWS: async (msg) => {
        switch (msg.type) {
          case "sonoff_device_hub/get_overview": return {
            catalog: { freshness: "fresh", outcome: "updated", last_checked_at: null, generated_at: null, safe_error: null, source_mode: "bundled", developer: state.developer },
            update_revision: 0, items: [...(state.missingDevice ? state.devices.slice(1) : state.devices), state.model], next_cursor: null, inventory_revision: "fixture", catalog_revision: 1,
          };
          case "sonoff_device_hub/get_catalog_source":
            return { mode: "bundled", developer: state.developer, allow_install: true };
          case "sonoff_device_hub/compare_extension_updates": return { compared: true, update_revision: 0 };

          case "sonoff_device_hub/get_catalog_device":
            if (state.delayDetail) await new Promise((resolve) => { state.resumeDetail = resolve; });
            return { ...state.model, blueprints: [], quirks: [], dashboard: [] };
          case "sonoff_device_hub/list_dashboard_cards":
            return { entity: null, items: [] };
          default: return { ...pageInfo, items: [] };
        }
      },
    };
  }, developer);
}
