import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import test from "node:test";
import { fileURLToPath } from "node:url";

import { chromium } from "../../frontend/node_modules/playwright/index.mjs";
import { countLabel, labelsFor } from "../../frontend/src/strings.ts";

const panelPath = fileURLToPath(
  new URL("../../custom_components/sonoff_device_hub/frontend/panel.js", import.meta.url),
);

function launchBrowser() {
  return chromium.launch({
    args: process.env.CI ? ["--no-sandbox", "--disable-dev-shm-usage"] : [],
  });
}

/** Reload Hub data through the HA connection, matching a reconnect. */
async function reloadHub(page) {
  await page.evaluate(() => {
    const connection = document.querySelector("sonoff-device-hub").hass.connection;
    connection.connected = false;
    connection.dispatchEvent(new Event("disconnected"));
    connection.connected = true;
    connection.dispatchEvent(new Event("ready"));
  });
}

test("The app bar opens the HA sidebar only when HA hides it", async () => {
  const browser = await launchBrowser();
  try {
    const page = await browser.newPage({ viewport: { width: 320, height: 700 } });
    // HA themes always define the background that the app bar shadow uses.
    await page.setContent(`<body style="margin:0;--primary-background-color:#fafafa">
      <sonoff-device-hub></sonoff-device-hub></body>`);
    await page.addScriptTag({ path: panelPath, type: "module" });
    // The button must work even while Hub data is still loading.
    const show = (narrow, extra = {}) => page.evaluate(async ([narrow, extra]) => {
      const panel = document.querySelector("sonoff-device-hub");
      window.hassBase ??= { connection: Object.assign(new EventTarget(), { connected: true }),
        callWS: () => new Promise(() => {}) };
      Object.assign(panel, { narrow, hass: { ...window.hassBase, dockedSidebar: "docked", ...extra } });
      await panel.updateComplete;
    }, [narrow, extra]);
    const toggle = page.getByRole("button", { name: "Sidebar toggle" });

    await show(false);
    assert.equal(await toggle.count(), 0);
    await show(false, { dockedSidebar: "always_hidden" });
    assert.equal(await toggle.count(), 1);
    await show(true, { kioskMode: true });
    assert.equal(await toggle.count(), 0);
    await show(true, { auth: { external: { config: { hasSidebar: true } } } });
    assert.equal(await toggle.count(), 0);

    await show(true);
    await page.evaluate(() => {
      window.toggled = 0;
      document.addEventListener("hass-toggle-menu", () => { window.toggled += 1; });
    });
    await toggle.click();
    assert.equal(await page.evaluate(() => window.toggled), 1);
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 320);

    // Only the content below the app bar scrolls, so the scrollbar starts under it.
    await page.setViewportSize({ width: 320, height: 80 });
    assert.deepEqual(await page.evaluate(() => {
      const root = document.querySelector("sonoff-device-hub").shadowRoot;
      const content = root.querySelector(".content");
      return {
        below: content.getBoundingClientRect().top === root.querySelector("header").getBoundingClientRect().bottom,
        contentScrolls: content.scrollHeight > content.clientHeight,
        pageScrolls: document.documentElement.scrollHeight > window.innerHeight,
      };
    }), { below: true, contentScrolls: true, pageScrolls: false });

    // The bar casts a shadow only while content is scrolled under it.
    const bar = page.locator("header");
    const scrollTo = (top) => page.locator(".content").evaluate((el, value) => { el.scrollTop = value; }, top);
    assert.equal(await page.locator("header.scrolled").count(), 0);
    const flat = await bar.evaluate((el) => getComputedStyle(el).boxShadow);
    await scrollTo(10);
    await page.locator("header.scrolled").waitFor();
    assert.notEqual(await bar.evaluate((el) => {
      el.getAnimations().forEach((animation) => animation.finish());
      return getComputedStyle(el).boxShadow;
    }), flat);
    await scrollTo(0);
    await page.locator("header:not(.scrolled)").waitFor();
  } finally {
    await browser.close();
  }
});

test("More actions closes on an outside press or Escape", async () => {
  const browser = await launchBrowser();
  try {
    const page = await browser.newPage();
    // The aside stands in for the HA sidebar and stops its own events.
    await page.setContent("<aside>Sidebar</aside><sonoff-device-hub></sonoff-device-hub>");
    await page.addScriptTag({ path: panelPath, type: "module" });
    await page.evaluate(() => {
      document.querySelector("aside").addEventListener("pointerdown", (event) => event.stopPropagation());
      document.querySelector("sonoff-device-hub").hass = {
        connection: Object.assign(new EventTarget(), { connected: true }),
        callWS: async ({ type }) => {
          switch (type.split("/")[1]) {
            case "get_overview": return {
              catalog: { revision: 1, freshness: "fresh", outcome: "updated", last_checked_at: null, generated_at: null, safe_error: null },
              update_revision: 0, items: [], next_cursor: null, inventory_revision: "fixture", catalog_revision: 1,
            };
            case "compare_extension_updates": return { compared: true, update_revision: 0 };
            default: return { items: [], next_cursor: null, inventory_revision: "fixture", catalog_revision: 1 };
          }
        },
      };
    });
    const toggle = page.getByRole("button", { name: "More actions" });
    const menu = page.getByRole("menu");

    await toggle.click();
    await menu.waitFor();
    await page.getByText("Sidebar").click();
    await menu.waitFor({ state: "detached" });

    // The same press still reaches the control under the pointer.
    await toggle.click();
    await menu.waitFor();
    await page.getByRole("button", { name: "Supported Devices", exact: true }).click();
    await menu.waitFor({ state: "detached" });
    await page.getByRole("heading", { name: "Supported Devices", level: 1 }).waitFor();

    await toggle.click();
    await menu.waitFor();
    await page.getByRole("menuitem", { name: "Download diagnostics" }).focus();
    await page.keyboard.press("Escape");
    await menu.waitFor({ state: "detached" });
    assert.equal(await toggle.evaluate((button) => button.matches(":focus")), true);

    // The button itself still opens and closes the menu.
    await toggle.click();
    await menu.waitFor();
    await toggle.click();
    await menu.waitFor({ state: "detached" });

    // A menu that was open when the connection dropped stays closed afterwards.
    await toggle.click();
    await menu.waitFor();
    await page.evaluate(() => {
      const { connection } = document.querySelector("sonoff-device-hub").hass;
      connection.connected = false;
      connection.dispatchEvent(new Event("disconnected"));
    });
    await toggle.waitFor({ state: "detached" });
    await page.evaluate(() => {
      const { connection } = document.querySelector("sonoff-device-hub").hass;
      connection.connected = true;
      connection.dispatchEvent(new Event("ready"));
    });
    await toggle.waitFor();
    assert.equal(await menu.count(), 0);
  } finally {
    await browser.close();
  }
});

test("The app bar returns to the parent list and keeps one row on narrow screens", async () => {
  const browser = await launchBrowser();
  try {
    const page = await browser.newPage({ viewport: { width: 1200, height: 260 } });
    await loadDiscoveryPanel(page);
    const bar = page.locator("header");
    const title = bar.locator("h1");
    const back = bar.getByRole("button", { name: "Back to My Devices" });
    const supported = page.getByRole("button", { name: "Supported Devices", exact: true });
    const content = page.locator(".content");
    const entry = page.getByRole("button", { name: /Bedroom/ });
    await page.evaluate(() => { window.discovery.failCard = false; });
    await entry.waitFor();
    assert.equal(await title.innerText(), "Sonoff Device Hub");
    // Match the native To-do lists title inset when the sidebar is docked.
    assert.equal((await title.boundingBox()).x - (await bar.boundingBox()).x, 36);
    // The bottom border stays inside the themed bar height.
    assert.equal((await bar.boundingBox()).height, 56);
    // The bar and its centered title follow independent HA theme settings.
    await bar.evaluate(el => {
      el.style.setProperty("--header-height", "64px");
      el.style.setProperty("--ha-font-size-xl", "24px");
      el.style.setProperty("--ha-line-height-condensed", "1.25");
    });
    const frame = await bar.boundingBox();
    const heading = await title.boundingBox();
    assert.equal(frame.height, 64);
    assert.equal(heading.height, 30);
    assert.ok(Math.abs(heading.y + heading.height / 2 - frame.y - frame.height / 2) <= 1);
    await bar.evaluate(el => el.removeAttribute("style"));
    assert.equal(await bar.locator("[aria-pressed]").count(), 0);
    assert.equal(await back.count(), 0);

    // A detail starts at its top even when the list was scrolled.
    await content.evaluate((el) => { el.scrollTop = 60; });
    await entry.evaluate((button) => button.click());
    await back.waitFor();
    assert.match(await title.innerText(), /Bedroom/);
    assert.equal(await content.evaluate((el) => el.scrollTop), 0);
    assert.equal(await supported.count(), 0);
    await back.click();
    await entry.waitFor();

    // The back arrow replaces the sidebar button on the supported list.
    await page.evaluate(() => { document.querySelector("sonoff-device-hub").narrow = true; });
    for (const width of [1200, 320, 700]) {
      await page.setViewportSize({ width, height: 600 });
      await bar.locator(".sidebar-toggle").waitFor();
      await supported.click();
      await page.getByRole("searchbox", { name: /model/i }).waitFor();
      assert.equal(await title.innerText(), "Supported Devices");
      assert.equal(await bar.locator(".sidebar-toggle").count(), 0);
      assert.ok(await bar.evaluate(el => el.scrollWidth <= el.clientWidth && el.clientHeight <= 56));
      await back.click();
      await entry.waitFor();
    }

    // Cards opened from Supported return to that list, not My Devices.
    await supported.click();
    await page.getByRole("button", { name: "More actions" }).click();
    await page.getByRole("menuitem", { name: "Manage installed cards" }).click();
    await bar.getByRole("heading", { name: "Manage installed cards" }).waitFor();
    await bar.getByRole("button", { name: "Back to Supported Devices" }).click();
    await page.getByRole("heading", { name: "Supported Devices", level: 1 }).waitFor();
  } finally {
    await browser.close();
  }
});

test("catalog source stays hidden until developer mode is enabled", async () => {
  const browser = await launchBrowser();
  try {
    const page = await browser.newPage();
    await page.setContent("<sonoff-device-hub></sonoff-device-hub>");
    await page.addScriptTag({ path: panelPath, type: "module" });
    await page.evaluate(() => {
      document.querySelector("sonoff-device-hub").hass = {
        connection: Object.assign(new EventTarget(), { connected: true }),
        callWS: async (msg) => {
          if (msg.type === "sonoff_device_hub/compare_extension_updates") return { compared: true, update_revision: 0 };
          switch (msg.type) {
            case "sonoff_device_hub/get_overview": return {
              catalog: { revision: 3, freshness: "fresh", last_checked_at: null, generated_at: null, outcome: "updated", safe_error: null, source_mode: "bundled", developer: false },
              update_revision: 0, items: [], next_cursor: null, inventory_revision: "fixture", catalog_revision: 1,
            };
            default: return { items: [], next_cursor: null, inventory_revision: "fixture", catalog_revision: 3 };
          }
        },
      };
    });
    await page.getByRole("button", { name: "More actions" }).click();
    await page.getByRole("menuitem", { name: "Download diagnostics" }).waitFor();
    assert.equal(await page.getByRole("menuitem", { name: "Refresh catalog" }).count(), 0);
    assert.equal(await page.getByRole("menuitem", { name: "Catalog source" }).count(), 0);
    assert.equal(await page.getByRole("radio", { name: "Official" }).count(), 0);
    assert.equal(await page.getByRole("radio", { name: "Custom URL" }).count(), 0);
    assert.equal(await page.getByRole("radio", { name: "Paste JSON" }).count(), 0);
  } finally {
    await browser.close();
  }
});

test("status panel uses HA auth, allows keyboard retry, and discards stale responses", async () => {
  const browser = await launchBrowser();

  try {
    const page = await browser.newPage();
    await page.setContent("<sonoff-device-hub></sonoff-device-hub>");
    await page.addScriptTag({ path: panelPath, type: "module" });
    await page.evaluate(() => {
      const panel = document.querySelector("sonoff-device-hub");
      const connection = Object.assign(new EventTarget(), { connected: true });
      const requests = [];
      const state = { connection, requests, missing: false };
      window.hubTest = state;
      panel.hass = {
        connection,
        language: "en",
        callWS: (message) => {
          if (message.type === "sonoff_device_hub/compare_extension_updates") return { compared: true, update_revision: 0 };
          // Let each connection resolve its own overview after the test advances.
          return new Promise((resolve, reject) => requests.push({ message, resolve, reject })).then(() => ({
            items: [], next_cursor: null, inventory_revision: "fixture", catalog_revision: 1, update_revision: 0,
            catalog: { freshness: state.missing ? "missing" : "fresh", outcome: "updated",
              last_checked_at: null, generated_at: null, safe_error: null },
          }));
        },
      };
    });
    await page.waitForFunction(() => window.hubTest.requests.length === 1);
    assert.deepEqual(await page.evaluate(() => window.hubTest.requests[0].message), {
      type: "sonoff_device_hub/get_overview", limit: 100,
    });

    await page.evaluate(() => window.hubTest.requests[0].reject(new Error("Test failure")));
    const retry = page.getByRole("button", { name: "Retry" });
    await retry.waitFor();
    assert.match(await page.getByRole("status").innerText(), /Unable to load/);
    await page.keyboard.press("Tab");
    assert.equal(await retry.evaluate((button) => button.matches(":focus-visible")), true);
    await page.keyboard.press("Enter");
    await page.waitForFunction(() => window.hubTest.requests.length === 2);

    await page.evaluate(() => {
      const { connection, requests } = window.hubTest;
      connection.connected = false;
      connection.dispatchEvent(new Event("disconnected"));
      requests[1].resolve({ app_version: "stale", readiness: "ready" });
    });
    await page.getByText("Reconnecting to Home Assistant…").waitFor();

    await page.evaluate(() => {
      const { connection, requests } = window.hubTest;
      connection.connected = true;
      connection.dispatchEvent(new Event("ready"));
      requests[2].resolve();
    });
    await page.getByRole("heading", { name: "My Devices", exact: true }).waitFor();
    assert.equal(await page.getByText("0.1.0").count(), 0);
    await page.getByText("No eligible SONOFF devices found.", { exact: true }).waitFor();
    assert.equal(await page.getByRole("button", { name: "Blueprints", exact: true }).count(), 0);
    assert.equal(await page.getByRole("button", { name: "ZHA Quirks", exact: true }).count(), 0);
    assert.equal(await page.getByRole("button", { name: "Device Panels", exact: true }).count(), 0);
    assert.equal(await page.getByText("Catalog up to date", { exact: true }).count(), 0);

    await page.evaluate(() => {
      const state = window.hubTest;
      state.missing = true;
      state.connection.connected = false;
      state.connection.dispatchEvent(new Event("disconnected"));
      state.connection.connected = true;
      state.connection.dispatchEvent(new Event("ready"));
      state.requests[3].resolve();
    });
    await page.getByText("Unable to load Device Hub data.").waitFor();
    await page.getByRole("button", { name: "Retry" }).waitFor();
    assert.equal(await page.getByText("No verified catalog").count(), 0);

    const count = await page.evaluate(() => {
      document.querySelector("sonoff-device-hub").remove();
      window.hubTest.connection.dispatchEvent(new Event("ready"));
      return window.hubTest.requests.length;
    });
    assert.equal(count, 4);
  } finally {
    await browser.close();
  }
});

test("startup not_ready keeps loading until the entry can answer", async () => {
  const browser = await launchBrowser();
  try {
    const page = await browser.newPage();
    await page.setContent("<sonoff-device-hub></sonoff-device-hub>");
    await page.addScriptTag({ path: panelPath, type: "module" });
    await page.evaluate(() => {
      const pending = ["unknown_command", "not_ready"];
      const panel = document.querySelector("sonoff-device-hub");
      panel.hass = {
        connection: Object.assign(new EventTarget(), { connected: true }),
        callWS: (message) => {
          if (message.type === "sonoff_device_hub/compare_extension_updates") return { compared: true, update_revision: 0 };
          if (message.type === "sonoff_device_hub/get_overview") {
            const code = pending.shift();
            if (code) return Promise.reject({ code, message: "starting" });
            return Promise.resolve({
              items: [], next_cursor: null, inventory_revision: "fixture", catalog_revision: null, update_revision: 0,
              catalog: { freshness: "fresh", outcome: "updated", safe_error: null, last_checked_at: null, generated_at: null },
            });
          }
          throw Error(message.type);
        },
      };
    });
    await page.getByText("Loading Device Hub…").waitFor();
    assert.equal(await page.getByRole("button", { name: "Retry" }).count(), 0);
    await page.getByRole("heading", { name: "My Devices", exact: true }).waitFor({ timeout: 5000 });
  } finally {
    await browser.close();
  }
});

test("My Devices combines local filters, keeps separate searches and recounts after reload", async () => {
  const browser = await launchBrowser();
  try {
    const page = await browser.newPage({ viewport: { width: 1200, height: 850 } });
    await page.setContent("<style>body { margin: 0 }</style><sonoff-device-hub></sonoff-device-hub>");
    await page.addScriptTag({ path: panelPath, type: "module" });
    await page.evaluate(() => {
      const base = { model: "TEST-VALVE", integration: "zha", state: "compatible",
        reasons: ["supported"], compatible_count: 3 };
      const devices = [
        { ...base, id: "a", name: "Bedroom radiator", update_available: true, compatible_count: 4,
          discovery_token: "a".repeat(64), new_extensions: [
            { type: "blueprint", id: "door" }, { type: "zha_quirk", id: "valve" },
          ] },
        { ...base, id: "b", name: "Hall radiator", integration: "mqtt", update_available: true },
        { ...base, id: "c", name: "Kitchen radiator", update_available: false },
        { ...base, id: "d", name: "Study sensor", model: null, compatible_count: 1 },
      ];
      window.requests = [];
      window.deviceRows = devices;
      document.querySelector("sonoff-device-hub").hass = {
        connection: Object.assign(new EventTarget(), { connected: true }),
        callWS: async ({ type }) => {
          window.requests.push(type);
          switch (type) {
            case "sonoff_device_hub/get_overview": return {
              catalog: { revision: 1, freshness: "fresh", outcome: "updated", last_checked_at: null, generated_at: null, safe_error: null },
              update_revision: 0, items: devices, next_cursor: null, inventory_revision: "fixture", catalog_revision: 1,
            };
            case "sonoff_device_hub/compare_extension_updates": return { compared: true, update_revision: 0 };
            default: throw Error(type);
          }
        },
      };
    });
    const search = page.getByRole("searchbox");
    const integration = page.getByRole("combobox", { name: "Integration" });
    const filters = page.getByRole("group", { name: "Device filters" });
    const rows = page.locator(".entry-body b");
    const clear = filters.getByRole("button", { name: "Clear filters" });
    await filters.getByRole("button", { name: "All 4", pressed: true }).waitFor();
    const initial = await page.evaluate(() => window.requests);
    assert.deepEqual(initial, ["sonoff_device_hub/get_overview", "sonoff_device_hub/compare_extension_updates"]);
    // Each label should wrap as a whole, including when a sidebar narrows the panel.
    for (const width of [320, 360, 390, 414, 768, 1200, 1440]) {
      await page.setViewportSize({ width, height: 850 });
      const layout = await page.locator(".entry-body").first().evaluate(body => {
        const status = body.querySelector(".update");
        const range = document.createRange();
        range.selectNodeContents(status);
        return { lines: range.getClientRects().length, fits: body.scrollWidth <= body.clientWidth };
      });
      assert.deepEqual(layout, { lines: 1, fits: true }, "Status layout at " + width);
      // Showing Clear must not resize the search field or move the first result.
      const added = filters.getByRole("button", { name: "New 1" });
      const before = [await added.boundingBox(), await search.boundingBox(), await rows.first().boundingBox()];
      assert.equal(await clear.count(), 0);
      await added.click();
      await clear.waitFor();
      assert.deepEqual([await added.boundingBox(), await search.boundingBox(), await rows.first().boundingBox()],
        before, "New filter layout at " + width);
      await clear.click();
    }
    await filters.getByRole("button", { name: "Updates 2" }).press("Enter");
    assert.deepEqual(await rows.allTextContents(), ["Bedroom radiator", "Hall radiator"]);
    await search.fill("  tEsT-VaLve ");
    await filters.getByRole("button", { name: "All 3" }).waitFor();
    await integration.selectOption("mqtt");
    assert.deepEqual(await rows.allTextContents(), ["Hall radiator"]);
    assert.match(await page.locator(".entry-body").innerText(), /Zigbee2MQTT/);
    await search.fill("bedroom");
    await page.getByText("No devices match your filters.").waitFor();
    await clear.click();
    assert.ok(await filters.getByRole("button", { name: "All 4", pressed: true })
      .evaluate((button) => button.matches(":focus")));
    assert.equal(await search.inputValue(), "");
    assert.equal(await integration.inputValue(), "all");
    assert.equal(await rows.count(), 4);
    assert.equal(await page.getByText("1 extension", { exact: true }).count(), 1);
    await integration.selectOption("zha");
    await search.fill("Radiator");
    await filters.getByRole("button", { name: "Updates 1" }).click();
    await filters.getByRole("button", { name: "All 2", pressed: false }).waitFor();
    assert.deepEqual(await rows.allTextContents(), ["Bedroom radiator"]);
    for (const width of [320, 390, 768, 1200]) {
      await page.setViewportSize({ width, height: 800 });
      assert.ok(await page.locator(".device-tools, .device-tools *").evaluateAll(
        (elements) => elements.every((el) => el.scrollWidth <= el.clientWidth || el.matches(".sr-only, input"))));
    }
    await page.getByRole("button", { name: "Supported Devices", exact: true }).click();
    assert.equal(await search.inputValue(), "");
    assert.equal(await filters.count(), 0);
    assert.equal(await integration.count(), 0);
    await search.fill("PUMP");
    await page.getByRole("button", { name: "Back to My Devices", exact: true }).click();
    assert.equal(await search.inputValue(), "Radiator");
    assert.equal(await integration.inputValue(), "zha");
    assert.deepEqual(await page.evaluate(() => window.requests), initial);
    await page.evaluate(() => { window.deviceRows[0].update_available = false; });
    await reloadHub(page);
    await filters.getByRole("button", { name: "Updates 0", pressed: true }).waitFor();
    await page.getByText("No updates available.").waitFor();
    assert.equal(await rows.count(), 0);
    await filters.getByRole("button", { name: "All 2" }).click();
    assert.deepEqual(await rows.allTextContents(), ["Bedroom radiator", "Kitchen radiator"]);
    await clear.click();
    await page.getByRole("button", { name: "Supported Devices", exact: true }).click();
    assert.equal(await search.inputValue(), "PUMP");

    // Exercise the HTML fallback with long labels and three wide counts.
    await page.getByRole("button", { name: "Back to My Devices" }).click();
    await page.locator("sonoff-device-hub").evaluate(el => {
      el.hass = { ...el.hass, language: "fr" };
      el.devices = Array.from({ length: 116 }, (_, index) => ({
        ...el.devices[0], id: "fixture-" + index, name: "Fixture " + index, update_available: index < 100,
      }));
    });
    const select = page.getByRole("combobox");
    const counts = page.locator(".device-filters .variant-count");
    for (const width of [320, 390, 848, 880, 1024, 1280]) {
      await page.setViewportSize({ width, height: 820 });
      assert.deepEqual(await counts.allTextContents(), ["116", "100", "116"]);
      const before = [await search.boundingBox(), await select.boundingBox()];
      await search.fill("Fixture 115");
      assert.deepEqual(await counts.allTextContents(), ["1", "0", "1"]);
      assert.deepEqual([await search.boundingBox(), await select.boundingBox()], before, "HTML fields at " + width);
      await search.fill("");
    }
  } finally {
    await browser.close();
  }
});

/** Load three independently discoverable extensions on a single device. */
async function loadDiscoveryPanel(page, preview = false) {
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
async function waitForIntersections(page) {
  await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
}

test("A missing blueprint status overrides stale records and Retry restores only the visible badge", async () => {
  const browser = await launchBrowser();
  try {
    const page = await browser.newPage({ viewport: { width: 360, height: 420 } });
    await loadDiscoveryPanel(page);
    await page.evaluate(() => Object.assign(window.discovery, {
      delay: false, failCard: false, failBlueprint: true,
    }));
    await page.getByRole("button", { name: /Bedroom/ }).click();
    const row = page.locator(".entries .card").filter({ hasText: "Average temperature" });
    await row.waitFor();
    assert.match(await row.innerText(), /Status unavailable/);
    assert.doesNotMatch(await row.innerText(), /Imported|Not imported|NEW|Delete|Import|Update/);
    assert.equal(await row.getByRole("link").count(), 0);
    assert.equal(await page.getByText("Some extension details could not be loaded.").count(), 0);
    await page.evaluate(() => {
      const hub = document.querySelector("sonoff-device-hub");
      const send = hub.hass.callWS;
      window.discovery.requests = [];
      hub.hass.callWS = msg => {
        window.discovery.requests.push(msg.type);
        return send(msg);
      };
    });
    const retry = row.getByRole("button", { name: "Retry" });
    await retry.click();
    await row.getByText("Status unavailable").waitFor();
    await page.evaluate(() => { window.discovery.pauseStatus = true; });
    await retry.click();
    await row.getByText("Checking status…").waitFor();
    assert.equal(await retry.isDisabled(), true);
    await page.evaluate(() => {
      window.discovery.failBlueprint = false;
      window.discovery.resumeStatus();
    });
    await row.getByRole("button", { name: "Import" }).waitFor();
    assert.equal(await retry.count(), 0);
    assert.deepEqual(await page.evaluate(() => window.discovery.requests.filter(
      type => !type.endsWith("/mark_extensions_seen"))), Array(2).fill("sonoff_device_hub/get_blueprint_lifecycle"));
    const badge = row.locator(".new-badge");
    await badge.scrollIntoViewIfNeeded();
    await page.waitForFunction(() => !window.discovery.unread.some(item => item.id === "average"));
    assert.equal(await badge.count(), 1);
  } finally {
    await browser.close();
  }
});

test("A late blueprint retry cannot change another device using the same blueprint", async () => {
  const browser = await launchBrowser();
  try {
    const page = await browser.newPage();
    await loadDiscoveryPanel(page);
    await page.evaluate(() => Object.assign(window.discovery, { delay: false, failBlueprint: true }));
    await page.getByRole("button", { name: /Bedroom/ }).click();
    const retry = page.getByRole("button", { name: "Retry" });
    await retry.waitFor();
    await page.evaluate(() => { window.discovery.pauseStatus = true; });
    await retry.click();
    await page.getByText("Checking status…").waitFor();
    await page.getByRole("button", { name: "Back to My Devices" }).click();
    await page.evaluate(() => { window.discovery.pauseStatus = false; });
    await page.getByRole("button", { name: /Hall/ }).click();
    await retry.waitFor();
    await page.evaluate(() => {
      window.discovery.failBlueprint = false;
      window.discovery.resumeStatus();
    });
    await waitForIntersections(page);
    assert.equal(await retry.count(), 1);
    assert.equal(await page.getByRole("button", { name: "Import" }).count(), 0);
  } finally {
    await browser.close();
  }
});

test("Preview explains hidden installs once and opens the saved source without granting permission", async () => {
  const browser = await launchBrowser();
  try {
    const page = await browser.newPage({ viewport: { width: 320, height: 680 } });
    await loadDiscoveryPanel(page, true);
    const notice = page.getByText("Preview mode", { exact: true });
    await page.getByRole("button", { name: /Bedroom/ }).waitFor();
    assert.equal(await notice.count(), 0);
    await page.evaluate(() => Object.assign(window.discovery, { delay: false, failCard: false }));
    await page.getByRole("button", { name: /Bedroom/ }).click();
    const groups = page.locator(".detail-groups");
    await groups.getByText("Not imported").waitFor();
    assert.equal(await notice.count(), 1);
    await groups.getByText("Installation and updates are disabled for this catalog source.").waitFor();
    assert.equal(await groups.getByRole("button", { name: /^(Install|Import|Update|Reinstall)$/ }).count(), 0);
    assert.ok(await groups.evaluate(el => el.scrollWidth <= el.clientWidth));
    await groups.getByRole("button", { name: "Catalog source" }).click();
    await page.getByRole("radio", { name: "Local ZIP" }).waitFor();
    assert.equal(await notice.count(), 0);
  } finally {
    await browser.close();
  }
});

test("New follows the half-visible badge boundary and waits for every submitted batch", async () => {
  const browser = await launchBrowser();
  try {
    const page = await browser.newPage({ viewport: { width: 360, height: 640 } });
    await loadDiscoveryPanel(page);
    const panel = page.locator("sonoff-device-hub");
    const entry = page.getByRole("button", { name: /Bedroom/ });
    const back = page.getByRole("button", { name: "Back to My Devices" });
    const badges = panel.locator(".new-badge");
    await panel.evaluate(host => {
      Object.assign(window.discovery, { delay: false, failCard: false, holdFirst: true });
      // Simulate a clipped HA panel inside the browser viewport.
      Object.assign(host.style, { height: "424px", minHeight: "0", overflow: "auto" });
    });
    await entry.click();
    await page.waitForFunction(() => window.discovery.received.length > 0);
    assert.deepEqual(await page.evaluate(() => window.discovery.received[0].extensions),
      [{ type: "zha_quirk", id: "valve" }]);
    assert.equal(await badges.count(), 3);
    // Clip the Blueprint one pixel short of half and then expose exactly half.
    for (const offset of [-1, 0]) {
      await panel.evaluate((host, offset) => {
        const badge = host.shadowRoot.querySelector('[data-id="average"].new-badge');
        const box = badge.getBoundingClientRect();
        host.style.height = (box.top - host.getBoundingClientRect().top + box.height / 2 + offset) + "px";
      }, offset);
      await waitForIntersections(page);
      if (offset < 0) assert.equal(await page.evaluate(() => window.discovery.received.length), 1);
    }
    await page.waitForFunction(() => window.discovery.received.length === 2);
    assert.deepEqual(await page.evaluate(() => window.discovery.received[1].extensions),
      [{ type: "blueprint", id: "average" }]);
    await back.click();
    await waitForIntersections(page);
    assert.equal(await page.evaluate(() => window.discovery.listReads), 1);
    await page.evaluate(() => window.discovery.release());
    await entry.getByText("1 new", { exact: true }).waitFor();
    await entry.click();
    const last = panel.locator('.new-badge[data-id="schedule"]');
    await last.waitFor();
    await waitForIntersections(page);
    assert.equal(await badges.count(), 1);
    assert.equal(await page.evaluate(() => window.discovery.received.length), 2);
    await last.scrollIntoViewIfNeeded();
    await page.waitForFunction(() => window.discovery.received.length === 3);
    await back.scrollIntoViewIfNeeded();
    await last.scrollIntoViewIfNeeded();
    assert.equal(await last.innerText(), "NEW");
    await back.click();
    await page.getByRole("button", { name: "New 0" }).waitFor();
    assert.equal(await page.evaluate(() => window.discovery.received.length), 3);
    assert.match(await entry.innerText(), /Update available/);
  } finally {
    await browser.close();
  }
});

test("New defers hidden details and stops acknowledging a rejected snapshot", async () => {
  const browser = await launchBrowser();
  try {
    const page = await browser.newPage({ viewport: { width: 360, height: 420 } });
    await loadDiscoveryPanel(page);
    await page.evaluate(() => {
      Object.assign(window.discovery, { delay: false, failCard: false, stale: true });
      Object.defineProperty(document, "hidden", { configurable: true, value: true });
      document.dispatchEvent(new Event("visibilitychange"));
    });
    const entry = page.getByRole("button", { name: /Bedroom/ });
    await entry.click();
    await page.locator(".new-badge").first().waitFor();
    await waitForIntersections(page);
    assert.equal(await page.evaluate(() => window.discovery.received.length), 0);
    await page.evaluate(() => {
      delete document.hidden;
      document.dispatchEvent(new Event("visibilitychange"));
    });
    await page.waitForFunction(() => window.discovery.received.length === 1);
    const first = await page.evaluate(() => window.discovery.received[0]);
    assert.deepEqual(first.extensions.map(item => item.id), ["valve"]);
    // Revealing two more badges must not send them against the rejected snapshot.
    await page.setViewportSize({ width: 1200, height: 900 });
    await waitForIntersections(page);
    assert.equal(await page.evaluate(() => window.discovery.received.length), 1);
    await page.getByRole("button", { name: "Back to My Devices" }).click();
    await page.waitForFunction(() => window.discovery.listReads === 2);
    assert.match(await entry.innerText(), /3 new/);
    await page.evaluate(() => { window.discovery.stale = false; });
    await entry.click();
    await page.waitForFunction(() => window.discovery.received.length === 2);
    const second = await page.evaluate(() => window.discovery.received[1]);
    assert.deepEqual(second.extensions.map(item => item.id).sort(), ["average", "schedule", "valve"]);
  } finally {
    await browser.close();
  }
});

test("New retries a failed receipt on re-entry and ignores missing status and other routes", async () => {
  const browser = await launchBrowser();
  try {
    const page = await browser.newPage({ viewport: { width: 360, height: 420 } });
    await loadDiscoveryPanel(page);
    await page.evaluate(() => Object.assign(window.discovery, {
      delay: false, failCard: false, failBlueprint: true, failSeen: true,
    }));
    await page.getByRole("button", { name: /Bedroom/ }).click();
    await page.waitForFunction(() => window.discovery.received.length === 1);
    assert.equal(await page.locator(".new-badge").count(), 2);
    await waitForIntersections(page);
    assert.equal(await page.evaluate(() => window.discovery.received.length), 1);
    await page.evaluate(() => { window.discovery.failSeen = false; });
    await page.setViewportSize({ width: 360, height: 250 });
    await waitForIntersections(page);
    await page.setViewportSize({ width: 360, height: 420 });
    await page.waitForFunction(() => window.discovery.received.length === 2);
    assert.deepEqual(await page.evaluate(() => window.discovery.received.map(r => r.extensions.map(e => e.id))),
      [["valve"], ["valve"]]);
    await page.evaluate(() => {
      history.pushState(null, "", "/config/blueprint/dashboard");
      window.dispatchEvent(new CustomEvent("location-changed"));
    });
    await page.locator('.new-badge[data-id="schedule"]').scrollIntoViewIfNeeded();
    await waitForIntersections(page);
    assert.equal(await page.evaluate(() => window.discovery.received.length), 2);
  } finally {
    await browser.close();
  }
});

test("Overview renders before comparison and refreshes changed update badges only once", async () => {
  const browser = await launchBrowser();
  try {
    const page = await browser.newPage();
    await page.setContent("<sonoff-device-hub></sonoff-device-hub>");
    await page.addScriptTag({ path: panelPath, type: "module" });
    await page.evaluate(() => {
      // Simulate a native import while the previous comparison is still displayed.
      window.reads = 0;
      document.querySelector("sonoff-device-hub").hass = {
        connection: Object.assign(new EventTarget(), { connected: true }),
        callWS: async ({ type }) => {
          if (type.endsWith("/compare_extension_updates")) {
            await new Promise(resolve => { window.finishCheck = resolve; });
            return { compared: true, update_revision: 1 };
          }
          if (!type.endsWith("/get_overview")) throw Error(type);
          const updated = ++window.reads > 1;
          return {
            catalog: { freshness: "fresh", outcome: "updated", safe_error: null, generated_at: null, last_checked_at: null },
            update_revision: Number(updated), next_cursor: null, inventory_revision: "fixture", catalog_revision: 1,
            items: [{ id: "a", name: "Bedroom", model: "TEST", integration: "zha", state: "compatible",
              reasons: [], compatible_count: 1, update_available: updated }],
          };
        },
      };
    });
    await page.getByRole("button", { name: /Bedroom/ }).waitFor();
    await page.getByRole("button", { name: "Updates …" }).waitFor();
    assert.equal(await page.evaluate(() => window.reads), 1);
    await page.evaluate(() => window.finishCheck());
    await page.getByRole("button", { name: "Updates 1" }).waitFor();
    await page.getByText("Update available", { exact: true }).waitFor();
    assert.equal(await page.evaluate(() => window.reads), 2);
  } finally {
    await browser.close();
  }
});

test("Catalog switch during comparison refreshes the list even when update badges stay the same", async () => {
  const browser = await launchBrowser();
  try {
    const page = await browser.newPage();
    await page.setContent("<sonoff-device-hub></sonoff-device-hub>");
    await page.addScriptTag({ path: panelPath, type: "module" });
    await page.evaluate(() => {
      window.reads = 0;
      document.querySelector("sonoff-device-hub").hass = {
        connection: Object.assign(new EventTarget(), { connected: true }),
        callWS: async ({ type }) => {
          if (type.endsWith("/compare_extension_updates")) {
            await new Promise(resolve => { window.finishCheck = resolve; });
            // Another administrator switched catalogs, but neither source has updates.
            return { compared: true, update_revision: 1 };
          }
          if (!type.endsWith("/get_overview")) throw Error(type);
          const switched = ++window.reads > 1;
          return {
            catalog: { freshness: "fresh", outcome: "updated", safe_error: null, generated_at: null, last_checked_at: null },
            update_revision: Number(switched), next_cursor: null, inventory_revision: "fixture", catalog_revision: switched ? 2 : 1,
            items: [{ id: switched ? "b" : "a", name: switched ? "Kitchen" : "Bedroom", model: "TEST", integration: "zha",
              state: "compatible", reasons: [], compatible_count: 1, update_available: false }],
          };
        },
      };
    });
    await page.getByRole("button", { name: /Bedroom/ }).waitFor();
    await page.getByRole("button", { name: "Updates …" }).waitFor();
    assert.equal(await page.evaluate(() => window.reads), 1);
    await page.evaluate(() => window.finishCheck());
    await page.getByRole("button", { name: /Kitchen/ }).waitFor();
    assert.equal(await page.getByRole("button", { name: /Bedroom/ }).count(), 0);
    assert.equal(await page.evaluate(() => window.reads), 2);
  } finally {
    await browser.close();
  }
});

test("New counts devices, acknowledges only rendered extensions and leaves updates independent", async () => {
  const browser = await launchBrowser();
  try {
    const page = await browser.newPage({ viewport: { width: 390, height: 844 } });
    await loadDiscoveryPanel(page);
    const filter = page.getByRole("button", { name: "New 1" });
    const source = page.getByRole("combobox", { name: "Integration" });
    const entry = page.getByRole("button", { name: /Bedroom/ });
    const back = page.getByRole("button", { name: "Back to My Devices" });
    await filter.click();
    assert.match(await entry.innerText(), /3 new.*Update available/s);
    await source.selectOption("mqtt");
    await page.getByText("No new extensions.").waitFor();
    await source.selectOption("zha");
    await entry.click();
    await page.waitForFunction(() => Boolean(window.discovery.resume));
    // The Quirk request starts even when the Blueprint response is still paused.
    assert.deepEqual(await page.evaluate(() => window.discovery.quirkRequests), ["a"]);
    await back.click();
    await page.evaluate(() => { window.discovery.delay = false; window.discovery.resume(); });
    assert.equal(await page.evaluate(() => window.discovery.received.length), 0);
    await entry.click();
    await page.waitForFunction(() => window.discovery.received.length === 1);
    assert.equal(await page.locator(".new-badge").count(), 2);
    const receipt = await page.evaluate(() => window.discovery.received[0]);
    assert.equal(receipt.device_id, "a");
    assert.equal(receipt.discovery_token, "a".repeat(64));
    assert.deepEqual(receipt.extensions.map(item => item.id).sort(), ["average", "valve"]);
    await back.click();
    await page.getByText("1 new", { exact: true }).waitFor();
    await page.evaluate(() => { window.discovery.failCard = false; });
    await entry.click();
    await page.waitForFunction(() => window.discovery.received.length === 2);
    assert.equal(await page.locator(".new-badge").innerText(), "NEW");
    await back.click();
    await page.getByRole("button", { name: "New 0", pressed: true }).waitFor();
    await page.getByRole("button", { name: "Updates 1" }).click();
    assert.match(await entry.innerText(), /Update available/);
    assert.equal(await entry.locator(".new-count").count(), 0);
    // Switching to the same model on MQTT must clear the ZHA detail and skip its request.
    await page.getByRole("button", { name: "Clear filters" }).click();
    const hall = page.getByRole("button", { name: /Hall/ });
    assert.match(await hall.innerText(), /2 extensions/);
    await hall.click();
    await page.getByRole("heading", { name: "Dashboard Cards" }).waitFor();
    assert.deepEqual(await page.locator(".detail-groups h3").allTextContents(),
      ["Recommended Automations Blueprint", "Dashboard Cards"]);
    assert.deepEqual(await page.evaluate(() => window.discovery.quirkRequests), ["a", "a", "a"]);
  } finally {
    await browser.close();
  }
});

test("Device views share artwork, link only to individual devices and keep Supported responsive and searchable", async () => {
  const browser = await launchBrowser();
  try {
    const page = await browser.newPage({ viewport: { width: 1200, height: 900 } });
    await page.route("http://127.0.0.1:18123/**", (route) => route.fulfill({
      contentType: "text/html", body: "<style>body { margin: 0 }</style><sonoff-device-hub></sonoff-device-hub>",
    }));
    await page.goto("http://127.0.0.1:18123/sonoff-device-hub");
    await page.addScriptTag({ path: panelPath, type: "module" });
    const png = readFileSync(new URL("../fixtures/device.png", import.meta.url), "base64");
    await page.evaluate((picture) => {
      // Assign capabilities to each fixture explicitly, independent of list position.
      const single = {
        manufacturer: "SONOFF", integrations: ["zha"], blueprint_count: 1,
        quirk_count: 0, card_count: 0, extension_count: 1, matched_count: 0,
        matched_device_ids: [], update_available: false,
      };
      const models = [
        { ...single, id: "test-sensor", model: ["TEST-SENSOR"], image_id: "a".repeat(32) },
        { ...single, id: "test-valve", model: ["TEST-VALVE", "TEST-ALIAS"], image_id: "a".repeat(32),
          integrations: ["mqtt", "zha"], matched_count: 2, matched_device_ids: ["a", "b"], update_available: true },
        { ...single, id: "test-pump", model: ["TEST-PUMP"], image_id: "b".repeat(32) },
        { ...single, id: "long-label", model: ["X".repeat(80)] },
      ];
      const devices = [
        { id: "a", name: "Bedroom radiator", integration: "zha" },
        { id: "b", name: "Hall radiator", integration: "mqtt" },
        { id: "unmatched", name: "X".repeat(90), integration: "zha" },
      ].map((device) => ({
        ...device, model: "TEST-VALVE",
        state: "compatible", reasons: ["supported"], compatible_count: 2, update_available: true,
      }));
      window.deviceInventory = devices;
      window.modelFixture = { models, reads: 0, outcome: "updated" };
      window.imageRequests = [];
      document.querySelector("sonoff-device-hub").hass = {
        connection: Object.assign(new EventTarget(), { connected: true }),
        fetchWithAuth: async (path) => {
          window.imageRequests.push(path);
          if (path.endsWith("b".repeat(32))) return new Response(null, { status: 404 });
          return new Response(Uint8Array.from(atob(picture), (c) => c.charCodeAt(0)),
            { headers: { "Content-Type": "image/png" } });
        },
        callWS: async (message) => {
          switch (message.type) {
            case "sonoff_device_hub/get_overview": return {
              catalog: { revision: 1, freshness: "fresh", outcome: "updated", last_checked_at: null, generated_at: null, safe_error: null },
              update_revision: 0, items: [...devices, ...models], next_cursor: null, inventory_revision: "fixture", catalog_revision: 1,
            };
            case "sonoff_device_hub/compare_extension_updates": return { compared: true, update_revision: 0 };

            case "sonoff_device_hub/get_quirk": return { quirk: null };
            case "sonoff_device_hub/get_catalog_device":
              window.modelFixture.reads++;
              if (window.modelFixture.missing) throw { code: "not_found" };
              return { ...models.find((item) => item.id === message.catalog_device_id),
                blueprints: [], quirks: [], dashboard: [] };
            case "sonoff_device_hub/list_dashboard_cards": return { items: [], entity: null };
            default:
              return { items: [],
                next_cursor: null, inventory_revision: "fixture", catalog_revision: 1 };
          }
        },
      };
    }, png);
    await page.getByRole("heading", { name: "My Devices", exact: true }).waitFor();
    const home = page.locator(".entry.card");
    const hero = page.locator(".device-hero");
    const deviceLink = hero.getByRole("link", { name: "View in Home Assistant", exact: true });
    await home.nth(1).locator("img").waitFor();
    // Both lists use the same decorative arrow, independent of product artwork.
    const arrows = home.locator("svg.entry-chevron[aria-hidden=true]");
    assert.equal(await arrows.count(), await home.count());
    const arrowPath = await arrows.first().locator("path").getAttribute("d");
    const picture = await home.first().locator("img").getAttribute("src");
    assert.ok(picture.startsWith("blob:"));
    assert.equal(await home.nth(1).locator("img").getAttribute("src"), picture);
    // A matching model string alone must not assign another device's artwork.
    assert.equal(await home.nth(2).locator(".product-image svg").count(), 1);
    await page.setViewportSize({ width: 320, height: 700 });
    assert.ok(await home.evaluateAll((buttons) => buttons.every((button) => button.scrollWidth <= button.clientWidth)));
    await home.nth(2).click();
    await hero.locator("svg").waitFor();
    await page.getByText("No extensions available for this device.").waitFor();
    assert.equal(await deviceLink.getAttribute("href"), "/config/devices/device/unmatched");
    assert.equal(await page.locator(".detail-groups section").count(), 0);
    assert.ok(await hero.evaluate((card) => card.scrollWidth <= card.clientWidth));
    // HA can remove the selected device before the Hub inventory is refreshed.
    await page.locator("sonoff-device-hub").evaluate((host) => {
      host.hass = { ...host.hass, devices: { a: {}, b: {} } };
    });
    await hero.getByText("This device is no longer available in Home Assistant.").waitFor();
    assert.equal(await deviceLink.count(), 0);
    await page.getByRole("button", { name: "Back to My Devices" }).click();
    await page.getByRole("searchbox").fill("hall");
    await home.locator("img").click();
    await hero.getByRole("heading", { name: "Hall radiator" }).waitFor();
    assert.equal(await hero.locator(".supported-integrations").innerText(), "Zigbee2MQTT");
    assert.equal(await deviceLink.getAttribute("href"), "/config/devices/device/b");
    assert.equal(await hero.locator("img").getAttribute("src"), picture);
    await page.getByRole("button", { name: "Back to My Devices" }).click();
    assert.equal(await page.getByRole("searchbox").inputValue(), "hall");
    await page.getByRole("searchbox").fill("");
    assert.deepEqual(await page.evaluate(() => window.imageRequests), ["/api/sonoff_device_hub/images/" + "a".repeat(32)]);
    await page.getByRole("button", { name: "Supported Devices", exact: true }).click();
    const cards = page.getByRole("listitem").getByRole("button");
    const valveCard = cards.filter({ hasText: "TEST-VALVE" });
    const sensorCard = cards.filter({ hasText: "TEST-SENSOR" });
    await valveCard.locator("img").waitFor();
    await sensorCard.locator("img").waitFor();
    assert.equal(await cards.locator("img").count(), 2);
    assert.equal(await cards.filter({ hasText: "TEST-PUMP" }).locator(".product-image svg").count(), 1);
    assert.equal(await cards.filter({ hasText: "X".repeat(80) }).locator(".product-image svg").count(), 1);
    assert.deepEqual(await page.evaluate(() => window.imageRequests),
      ["a", "b"].map((key) => "/api/sonoff_device_hub/images/" + key.repeat(32)));
    assert.match(await valveCard.innerText(), /In home: 2.*TEST-VALVE.*Zigbee2MQTT.*ZHA.*1 extension/s);
    const updateIcon = valveCard.getByRole("img", { name: "Update available" });
    assert.ok(await updateIcon.isVisible());
    assert.equal(await updateIcon.getAttribute("title"), "Update available");
    assert.equal(await sensorCard.locator(".supported-count .update").count(), 0);
    // Navigation remains at the edge even when a model has an update.
    assert.equal(await cards.locator(".supported-count .entry-chevron").count(), await cards.count());
    assert.equal(await valveCard.locator(".entry-chevron path").getAttribute("d"), arrowPath);
    const countBox = await valveCard.locator(".supported-count > span").first().boundingBox();
    const iconBox = await updateIcon.boundingBox();
    assert.ok(iconBox.x - (countBox.x + countBox.width) < iconBox.width);
    assert.doesNotMatch(await sensorCard.innerText(), /In home|Zigbee2MQTT|Update available/);
    // The group stays compact while the full set remains available on hover.
    assert.equal(await valveCard.locator("b").innerText(), "TEST-VALVE");
    assert.equal(await valveCard.locator(".variant-count").innerText(), "+1");
    assert.equal(await valveCard.locator(".supported-title").getAttribute("title"), "TEST-VALVE / TEST-ALIAS");
    assert.equal(await sensorCard.locator(".variant-count").count(), 0);

    // A custom accent and dark surface must leave both platform markers intact.
    await page.locator("sonoff-device-hub").evaluate(host => {
      host.style.setProperty("--primary-color", "#aa88ff");
      host.style.setProperty("--card-background-color", "#222");
      host.style.setProperty("--primary-text-color", "#eee");
      host.style.setProperty("--ha-font-size-l", "21px");
      host.style.setProperty("--ha-font-weight-medium", "530");
    });
    assert.deepEqual(await valveCard.locator("b").evaluate(el => {
      const style = getComputedStyle(el);
      return [style.fontSize, style.fontWeight];
    }), ["21px", "530"]);
    /** Check the two platform markers on the same model in both views. */
    const checkMarkers = async (container, display) => {
      // Labels remain visible even when the narrow grid hides the dots.
      for (const [platform, color] of [["zha", "rgb(236, 4, 68)"], ["mqtt", "rgb(255, 192, 56)"]]) {
        const label = container.locator(`.supported-integrations .${platform}`);
        assert.ok(await label.isVisible());
        assert.deepEqual(await label.evaluate(el => {
          const marker = getComputedStyle(el, "::before");
          return [marker.display, marker.backgroundColor];
        }), [display, color]);
      }
    };

    // The HA sidebar can narrow the panel even on a wide screen.
    for (const [width, columns, viewport = 1200] of [
      [1200, 4], [800, 3], [320, 2], [280, 1], [320, 2, 320], [390, 2, 390],
    ]) {
      await page.setViewportSize({ width: viewport, height: 844 });
      await page.locator("sonoff-device-hub").evaluate((host, size) => { host.style.width = size + "px"; }, width);
      const layout = await cards.evaluateAll((buttons) => ({
        columns: new Set(buttons.map((button) => button.getBoundingClientRect().left)).size,
        fits: buttons.every((button) => button.scrollWidth <= button.clientWidth &&
          button.getBoundingClientRect().right <= button.getRootNode().host.getBoundingClientRect().right),
      }));
      assert.deepEqual(layout, { columns, fits: true }, `panel ${width} in viewport ${viewport}`);
      await checkMarkers(valveCard, width >= 800 ? "inline-block" : "none");
      // An available update must not add a second line below the count.
      assert.equal((await valveCard.locator(".supported-count").boundingBox()).height,
        (await sensorCard.locator(".supported-count").boundingBox()).height);
    }

    const search = page.getByRole("searchbox");
    await search.fill("missing");
    await page.getByText("No results for this search.").waitFor();
    assert.equal(await cards.count(), 0);
    const summary = page.locator(".supported-tools .summary");
    assert.equal(await summary.innerText(), "0 models");
    await search.fill(" sensor ");
    assert.equal(await summary.innerText(), "1 model");
    await search.fill("alias");
    assert.equal(await cards.count(), 1);
    assert.equal(await cards.locator("b").innerText(), "TEST-ALIAS");
    assert.equal(await cards.locator(".variant-count").innerText(), "+1");
    await search.fill("sonoff");
    assert.equal(await cards.count(), 4);
    assert.equal(await summary.innerText(), "4 models · 1 update available");
    await search.fill("valve");
    assert.equal(await cards.count(), 1);
    assert.equal(await summary.innerText(), "1 model · 1 update available");
    await page.keyboard.press("Tab");
    assert.equal(await cards.evaluate((button) => button.matches(":focus-visible")), true);
    await page.keyboard.press("Enter");
    await page.getByRole("heading", { name: "TEST-VALVE", level: 1 }).waitFor();
    await page.getByText("No extensions available for this model.").waitFor();
    assert.equal(await hero.locator("h2").innerText(), "TEST-VALVE");
    await checkMarkers(hero, "inline-block");
    assert.equal(await hero.locator(".variant-count").innerText(), "+1");
    assert.equal(await hero.locator(".model-aliases").count(), 0);
    await hero.getByRole("button", { name: "Show all models", expanded: false }).click();
    await hero.getByRole("button", { name: "Hide models", expanded: true }).waitFor();
    assert.equal(await hero.locator(".model-aliases").innerText(), "TEST-VALVE · TEST-ALIAS");
    assert.match(await hero.innerText(), /SONOFF.*Zigbee2MQTT.*ZHA.*In home: 2/s);
    assert.equal(await deviceLink.count(), 0);
    assert.equal(await hero.locator("img").getAttribute("src"), picture);
    await page.getByRole("button", { name: "Back to Supported" }).click();
    assert.equal(await search.inputValue(), "valve");
    assert.equal(await cards.count(), 1);
    assert.equal(await cards.locator("img").getAttribute("src"), picture);
    assert.equal(await page.evaluate(() => window.imageRequests.length), 2);
    await search.fill("alias");
    await cards.click();
    await page.getByRole("heading", { name: "TEST-ALIAS", level: 1 }).waitFor();
    assert.equal(await hero.locator("h2").innerText(), "TEST-ALIAS");
    assert.equal(await hero.locator(".variant-count").innerText(), "+1");
    await page.getByRole("button", { name: "Back to Supported" }).click();
    await search.fill("valve");

    // Both a failed download and a missing reference keep the model detail usable.
    for (const term of ["pump", "xxx"]) {
      await search.fill(term);
      await cards.locator(".product-image svg").click();
      await hero.locator("svg").waitFor();
      assert.equal(await hero.locator("img").count(), 0);
      assert.equal(await hero.locator(".supported-owned").count(), 0);
      assert.equal(await deviceLink.count(), 0);
      assert.ok(await hero.evaluate((card) => card.scrollWidth <= card.clientWidth));
      await page.getByRole("button", { name: "Back to Supported" }).click();
      assert.equal(await search.inputValue(), term);
    }

    // Reload the selected model by ID, even when the label and search results change.
    await search.fill("sensor");
    await cards.click();
    await hero.getByText("TEST-SENSOR").waitFor();
    await page.evaluate(() => {
      window.modelFixture.models.find((item) => item.id === "test-sensor").model = ["Sensor revised"];
    });
    await reloadHub(page);
    await hero.getByText("Sensor revised").waitFor();
    const reads = await page.evaluate(() => {
      window.modelFixture.missing = true;
      return window.modelFixture.reads;
    });
    await reloadHub(page);
    const retired = page.getByText("This model is no longer available in the current catalog.");
    await retired.waitFor();
    assert.equal(await page.evaluate(() => window.modelFixture.reads), reads + 1);
    await page.evaluate(() => { window.modelFixture.missing = false; });
    await cards.click();
    await hero.waitFor();
    await page.evaluate(() => {
      const { models } = window.modelFixture;
      const index = models.findIndex((item) => item.id === "test-sensor");
      if (index < 0) throw new Error("Missing sensor fixture");
      models.splice(index, 1);
    });
    await reloadHub(page);
    await retired.waitFor();
    assert.equal(await search.inputValue(), "sensor");
    assert.equal(await summary.innerText(), "0 models");
    await search.fill("xxx");

    // Two instances share a model and image. HA must receive the selected registry ID.
    await page.getByRole("button", { name: "Back to My Devices", exact: true }).click();
    const beforeFiltering = await page.evaluate(() => window.imageRequests);
    await page.getByRole("button", { name: "Updates 3" }).click();
    // Filtering within this mounted panel must reuse the same decoded product image.
    await page.getByRole("combobox", { name: "Integration" }).selectOption("mqtt");
    assert.equal(await home.locator("img").getAttribute("src"), picture);
    await page.getByRole("combobox", { name: "Integration" }).selectOption("all");
    assert.equal(await home.first().locator("img").getAttribute("src"), picture);
    assert.deepEqual(await page.evaluate(() => window.imageRequests), beforeFiltering);
    for (const [term, id] of [["bedroom", "a"], ["hall", "b"]]) {
      const integration = page.getByRole("combobox", { name: "Integration" });
      const selected = id === "a" ? "zha" : "mqtt";
      await integration.selectOption(selected);
      await search.fill(term);
      await home.click();
      await deviceLink.press("Enter");
      assert.equal(new URL(page.url()).pathname, "/config/devices/device/" + id);
      await page.goBack();
      // HA may rebuild the custom panel on the same connection.
      await page.evaluate((remove) => {
        const previous = document.querySelector("sonoff-device-hub");
        const next = document.createElement("sonoff-device-hub");
        if (remove) window.deviceInventory.splice(1, 1);
        next.hass = previous.hass;
        previous.replaceWith(next);
      }, id === "b");
      if (id === "a") {
        await hero.getByRole("heading", { name: "Bedroom radiator" }).waitFor();
        await page.getByRole("button", { name: "Back to My Devices" }).click();
      } else {
        await page.getByText("This device is no longer available in Home Assistant.").waitFor();
        assert.equal(await deviceLink.count(), 0);
      }
      assert.equal(await search.inputValue(), term);
      assert.equal(await integration.inputValue(), selected);
      await page.getByRole("button", { name: /^Updates /, pressed: true }).waitFor();
    }
    await page.getByRole("button", { name: "Supported Devices", exact: true }).click();
    assert.equal(await search.inputValue(), "xxx");
  } finally {
    await browser.close();
  }
});

test("Artwork survives leaving the panel and is released only when the catalog retires it", async () => {
  const browser = await launchBrowser();
  try {
    const page = await browser.newPage();
    await page.route("http://127.0.0.1:18123/**", (route) => route.fulfill({
      contentType: "text/html", body: "<sonoff-device-hub></sonoff-device-hub>",
    }));
    await page.goto("http://127.0.0.1:18123/sonoff-device-hub");
    await page.addScriptTag({ path: panelPath, type: "module" });
    const png = readFileSync(new URL("../fixtures/device.png", import.meta.url), "base64");
    await page.evaluate((picture) => {
      const state = { image: "a".repeat(32), requests: [], held: [], hold: false, fail: false };
      window.artwork = state;
      const hass = {
        connection: Object.assign(new EventTarget(), { connected: true }),
        fetchWithAuth: async (path) => {
          state.requests.push(path.split("/").pop()[0]);
          if (state.hold) await new Promise((resolve) => state.held.push(resolve));
          if (state.fail) return new Response(null, { status: 404 });
          return new Response(Uint8Array.from(atob(picture), (c) => c.charCodeAt(0)),
            { headers: { "Content-Type": "image/png" } });
        },
        callWS: async ({ type }) => {
          const page = (items) => ({ items, next_cursor: null, inventory_revision: "fixture", catalog_revision: 1 });
          switch (type.split("/")[1]) {
            case "get_overview": return {
              catalog: { revision: 1, freshness: "fresh", outcome: "updated", last_checked_at: null, generated_at: null, safe_error: null },
              update_revision: 0, items: [
              { id: "a", name: "Test valve", integration: "zha", model: "TEST-VALVE",
              state: "compatible", reasons: ["supported"], compatible_count: 1, update_available: false },
              { id: "test-valve", manufacturer: "SONOFF",
              model: ["TEST-VALVE"], integrations: ["zha"], blueprint_count: 1, quirk_count: 0, card_count: 0,
              extension_count: 1, matched_count: 1, matched_device_ids: ["a"], update_available: false,
              image_id: state.image }], next_cursor: null, inventory_revision: "fixture", catalog_revision: 1,
            };
            case "compare_extension_updates": return { compared: true, update_revision: 0 };

            default: return page([]);
          }
        },
      };
      state.hass = hass;
      // HA can build a new panel for every visit on the same connection.
      state.leave = () => document.querySelector("sonoff-device-hub").remove();
      state.enter = () => {
        const panel = document.createElement("sonoff-device-hub");
        panel.hass = hass;
        document.body.append(panel);
      };
      document.querySelector("sonoff-device-hub").hass = hass;
    }, png);
    const entry = page.locator(".entry.card");
    const image = entry.locator("img");
    const requests = () => page.evaluate(() => window.artwork.requests.join(""));
    const readable = (url) => page.evaluate((src) => fetch(src).then(() => true, () => false), url);
    await image.waitFor();
    const first = await image.getAttribute("src");

    // The first list drawn by a new panel already has the picture. No placeholder and no request.
    await page.evaluate(() => { window.artwork.leave(); window.artwork.enter(); });
    await entry.waitFor();
    assert.equal(await entry.locator(".product-image svg").count(), 0);
    assert.equal(await image.getAttribute("src"), first);
    // A reconnect keeps the same picture.
    await page.evaluate(() => {
      const { connection } = window.artwork.hass;
      connection.connected = false;
      connection.dispatchEvent(new Event("disconnected"));
    });
    await entry.waitFor({ state: "detached" });
    await page.evaluate(() => {
      const { connection } = window.artwork.hass;
      connection.connected = true;
      connection.dispatchEvent(new Event("ready"));
    });
    await entry.waitFor();
    assert.equal(await image.getAttribute("src"), first);
    assert.equal(await requests(), "a");

    // A changed catalog releases the old picture and loads the new one.
    await page.evaluate(() => { window.artwork.image = "b".repeat(32); });
    await reloadHub(page);
    await page.waitForFunction((old) => {
      const src = document.querySelector("sonoff-device-hub").shadowRoot.querySelector(".entry.card img")?.src;
      return src && src !== old;
    }, first);
    assert.equal(await requests(), "ab");
    assert.equal(await readable(first), false);
    assert.equal(await readable(await image.getAttribute("src")), true);

    // Leaving during a download must not block the next panel, whichever request finishes first.
    await page.evaluate(() => Object.assign(window.artwork, { image: "c".repeat(32), hold: true }));
    await reloadHub(page);
    await page.waitForFunction(() => window.artwork.held.length === 1);
    await page.evaluate(() => { window.artwork.leave(); window.artwork.enter(); });
    await page.waitForFunction(() => window.artwork.held.length === 2);
    assert.equal(await entry.locator(".product-image svg").count(), 1);
    await page.evaluate(() => { window.artwork.hold = false; window.artwork.held.forEach((resolve) => resolve()); });
    await image.waitFor();
    assert.equal(await requests(), "abcc");
    assert.equal(await readable(await image.getAttribute("src")), true);

    // A failed picture is not kept. The next visit asks for it again.
    await page.evaluate(() => Object.assign(window.artwork, { image: "d".repeat(32), fail: true }));
    await reloadHub(page);
    await page.waitForFunction(() => window.artwork.requests.length === 5);
    await entry.locator(".product-image svg").waitFor();
    await page.evaluate(() => { window.artwork.fail = false; window.artwork.leave(); window.artwork.enter(); });
    await image.waitFor();
    assert.equal(await requests(), "abccdd");
  } finally {
    await browser.close();
  }
});

test("Supported groups extensions in English and adapts to the space left by the HA sidebar", async () => {
  const browser = await launchBrowser();
  try {
    const page = await browser.newPage();
    await page.route("http://127.0.0.1:18123/**", (route) => route.fulfill({
      contentType: "text/html", body: "<style>body { margin: 0 }</style><sonoff-device-hub></sonoff-device-hub>",
    }));
    await page.goto("http://127.0.0.1:18123/sonoff-device-hub");
    await page.addScriptTag({ path: panelPath, type: "module" });
    await page.evaluate(() => {
      const model = {
        id: "test-valve", manufacturer: "SONOFF", model: ["TEST-VALVE"], integrations: ["zha", "mqtt"],
        blueprint_count: 2, quirk_count: 1, card_count: 1, extension_count: 4,
        matched_count: 0, matched_device_ids: [],
      };
      const card = {
        id: "schedule", title: "Weekly schedule", integrations: ["mqtt"], element: "schedule",
        author: "Author", repository: "", source: "extensions", state: "available",
        installed_tag: null, candidate_tag: "v1.0.0", candidate_digest: null, available_version: "1.0.0",
        previous_url: null, resource_url: null, owned: false, withdrawn: false,
      };
      document.querySelector("sonoff-device-hub").hass = {
        language: "en", locale: { language: "en" }, connection: Object.assign(new EventTarget(), { connected: true }),
        callWS: async (msg) => {
          switch (msg.type) {
            case "sonoff_device_hub/get_overview": return {
              catalog: { freshness: "fresh", outcome: "updated", last_checked_at: null, generated_at: null, safe_error: null, local_preview: !!window.preview, source_mode: "bundled", },
              update_revision: 0, items: [model], next_cursor: null, inventory_revision: "fixture", catalog_revision: 1,
            };
            case "sonoff_device_hub/compare_extension_updates": return { compared: true, update_revision: 0 };
            case "sonoff_device_hub/get_catalog_device": return {
              ...model, dashboard: [card], quirks: [{ id: "valve", quirk_path: "valve" }],
              blueprints: ["link", "schedule"].map((id) => ({
                integrations: id === "link" ? ["zha", "mqtt"] : ["zha"],
                id, name: id + "X".repeat(90), test_only: false, source_path: id + ".yaml",
              })),
            };
            case "sonoff_device_hub/get_blueprint_lifecycle":
              if (window.failLink && msg.extension_id === "link") return { imported: false };
              return {
                imported: true, path: msg.extension_id === "link" ? "test/door & window.yaml" : null,
                source_url: "https://example.test/" + msg.extension_id + ".yaml",
                installed_version: "1.0.0", available_version: "1.0.1", update_available: true,
                remove_in_settings: false,
              };
            case "sonoff_device_hub/get_quirk": return { quirk: {
              extension_id: msg.extension_id, device_id: "catalog", device_model: model.model.join(" / "), state: "idle",
              available_version: "1.0.0", installed_version: window.oldQuirk ? "0.9.0" : null, legacy_installed: false,
              update_available: !!window.oldQuirk, zha_configured: false,
              operation_id: null, pending_action: null,
            } };
            case "sonoff_device_hub/list_dashboard_cards":
              if (window.failCards) throw Error("Card status unavailable");
              return { items: [card], entity: null };
            default: return { items: [],
              next_cursor: null, inventory_revision: "fixture", catalog_revision: 1 };
          }
        },
      };
    });
    await page.getByRole("button", { name: "Supported Devices", exact: true }).click();
    const product = page.getByRole("button", { name: /TEST-VALVE/ });
    await product.click();
    const groups = page.locator(".detail-groups");
    await groups.getByRole("heading", { name: "Dashboard Cards" }).waitFor();
    assert.deepEqual(await groups.locator("h3").allTextContents(),
      ["Device Enhancements ZHA Quirk", "Recommended Automations Blueprint", "Dashboard Cards"]);
    assert.equal(await groups.locator(".entries .card").count(), 2);
    assert.equal(await groups.locator(".blueprint-guide").count(), 1);
    const enhancement = groups.getByRole("region", { name: "Device Enhancements" });
    await enhancement.getByText("This device requires ZHA for enhancements.").waitFor();
    assert.ok(await enhancement.getByRole("button", { name: "Install", exact: true }).isDisabled());
    // A previously installed module remains removable after deleting the ZHA entry.
    await page.getByRole("button", { name: "Back to Supported" }).click();
    await page.evaluate(() => { window.oldQuirk = true; });
    await product.click();
    assert.ok(await enhancement.getByRole("button", { name: "Update" }).isDisabled());
    assert.ok(await enhancement.getByRole("button", { name: "Uninstall" }).isEnabled());
    await page.evaluate(() => { window.oldQuirk = false; });
    assert.equal(await groups.getByText("1.0.0 → 1.0.1").count(), 2);
    assert.equal(await groups.getByText("Zigbee2MQTT").count(), 1);
    assert.deepEqual(await groups.locator(".entries .card-meta .muted").allTextContents(), ["ZHA · Z2M", "ZHA"]);
    assert.equal(await groups.getByText("v1.0.0", { exact: true }).count(), 0);
    for (const [viewport, width, split] of [[1440, 1440, true], [1200, 790, false], [1200, 560, false],
      [768, 768, false], [390, 390, false], [320, 320, false]]) {
      await page.setViewportSize({ width: viewport, height: 844 });
      const layout = await page.locator("sonoff-device-hub").evaluate((host, size) => {
        host.style.width = size + "px";
        const root = host.shadowRoot;
        const hero = root.querySelector(".device-hero").getBoundingClientRect();
        const extensions = root.querySelector(".detail-groups").getBoundingClientRect();
        return {
          split: hero.right < extensions.left, stacked: hero.bottom < extensions.top,
          fits: [...root.querySelectorAll(".detail-layout, .card, .actions, .card-meta")].every(
            (item) => item.scrollWidth <= item.clientWidth && item.getBoundingClientRect().right <= size),
        };
      }, width);
      assert.deepEqual(layout, { split, stacked: !split, fits: true }, "Available panel width " + width);
    }
    const open = groups.locator(".entries").getByRole("link");
    assert.equal(await open.count(), 2);
    assert.equal(await open.first().getAttribute("href"), "/config/blueprint/dashboard?search=test%2Fdoor%20%26%20window.yaml");
    await groups.getByText("Search for schedule.yaml", { exact: true }).waitFor();
    // Return via the HA router and check that it restores the same model.
    for (const [action, expected] of [
      [open.first(), "/config/blueprint/dashboard?search=test%2Fdoor%20%26%20window.yaml"],
      [open.last(), "/config/blueprint/dashboard"],
      [groups.getByRole("button", { name: "Update", exact: true }).last(),
        "/config/blueprint/dashboard/import?blueprint_url=https%3A%2F%2Fexample.test%2Fschedule.yaml"],
    ]) {
      await action.click();
      assert.equal(page.url(), "http://127.0.0.1:18123" + expected);
      await page.goBack();
      await page.evaluate(() => window.dispatchEvent(new CustomEvent("location-changed")));
      await page.getByRole("button", { name: "Back to Supported" }).waitFor();
      await open.last().waitFor();
    }
    await page.getByRole("button", { name: "Back to Supported" }).click();
    await page.evaluate(() => { window.failCards = true; });
    await product.click();
    await page.getByText("Some extension details could not be loaded.").waitFor();
    assert.equal(await groups.locator("section").count(), 2);
    assert.equal(await groups.getByRole("button", { name: "Update", exact: true }).count(), 2);
    // A validated source can still be in preview while an individual status is malformed.
    await page.evaluate(() => {
      window.preview = window.failLink = true;
      document.querySelector("sonoff-device-hub").hass.connection.dispatchEvent(new Event("ready"));
    });
    // Reconnection reloads the open model directly, including its new permissions.
    await groups.getByText("Status unavailable").waitFor();
    assert.equal(await product.count(), 0);
    assert.equal(await groups.getByText("Preview mode", { exact: true }).count(), 1);
    assert.equal(await groups.getByRole("button", { name: /^(Install|Update)$/ }).count(), 0);
    assert.equal(await groups.getByRole("button", { name: "Delete" }).count(), 1);
    assert.equal(await groups.getByRole("link").count(), 1);
    await page.evaluate(() => { window.failLink = false; });
    await groups.getByRole("button", { name: "Retry" }).click();
    await groups.getByRole("link").nth(1).waitFor();
    assert.equal(await groups.getByRole("button", { name: "Delete" }).count(), 2);
    assert.equal(await groups.getByRole("button", { name: "Update" }).count(), 0);
    await page.getByText("Some extension details could not be loaded.").waitFor();
  } finally {
    await browser.close();
  }
});

test("device-first home opens a managed device detail without top-level extension tabs", async () => {
  const browser = await launchBrowser();
  try {
    const page = await browser.newPage();
    let confirmDelete = false;
    let confirmBackup = false;
    const dialogMessages = [];
    page.on("dialog", (dialog) => {
      dialogMessages.push(dialog.message());
      const accepted = dialog.message().startsWith("Back up") ? confirmBackup : confirmDelete;
      return accepted ? dialog.accept() : dialog.dismiss();
    });
    await page.route("http://127.0.0.1:18123/**", (route) => route.fulfill({
      contentType: "text/html", body: "<sonoff-device-hub></sonoff-device-hub>",
    }));
    await page.goto("http://127.0.0.1:18123/sonoff-device-hub");
    await page.addScriptTag({ path: panelPath, type: "module" });
    await page.evaluate(() => {
      const host = document.querySelector("sonoff-device-hub");
      const connection = Object.assign(new EventTarget(), { connected: true });
      const fixture = {
        imported: true, inUse: true, approvals: [], prepareCount: 0, quirkRequests: [],
        quirkAction: null, quirkPlanVersion: "1.0.0",
        quirk: {
          extension_id: "sonoff.test-panel", installed_version: "1.0.0", zha_configured: true,
          available_version: "1.0.0", legacy_installed: false, update_available: false,
          device_id: "dev-1", device_model: "TEST-PANEL", state: "idle",
          operation_id: null, pending_action: null,
        },
      };
      window.blueprintFixture = fixture;
      host.hass = {
        connection,
        callWS: async (message) => {
          if (message.type === "sonoff_device_hub/compare_extension_updates") return { compared: true, update_revision: 0 };
          switch (message.type) {
            case "sonoff_device_hub/get_overview": return {
              catalog: { revision: 3, freshness: "fresh", outcome: "updated", last_checked_at: null, generated_at: null, safe_error: null },
              update_revision: 0, items: [{
                id: "dev-1", name: "TEST-PANEL", model: "TEST-PANEL", integration: "zha",
                state: "compatible", reasons: ["supported"], compatible_count: 2, update_available: true,
              }, {
                id: "test-panel", manufacturer: "SONOFF", model: ["TEST-PANEL"], integrations: ["zha"],
                blueprint_count: 1, quirk_count: 1, card_count: 0, extension_count: 2,
                matched_count: 1, matched_device_ids: ["dev-1"], update_available: true,
            }], next_cursor: null, inventory_revision: "fixture", catalog_revision: 1,
            };
            case "sonoff_device_hub/list_extensions":
              if (message.device_id === "dev-1") {
                return { items: [{
                  id: "sonoff.average-temperature", name: "Remote temperature average",
                  models: ["TEST-PANEL"], publisher: "SONOFF", repository: "sonoff-device-hub-extensions",
                  test_only: false, selection: { version: null, state: "available" },
                }], next_cursor: null, inventory_revision: "fixture", catalog_revision: 3 };
              }
              return { items: [], next_cursor: null, inventory_revision: "fixture", catalog_revision: 3 };
            case "sonoff_device_hub/list_blueprint_installations":
              return { items: fixture.imported ? [{ extension_id: "sonoff.average-temperature" }] : [] };
            case "sonoff_device_hub/list_dashboard_cards": return { items: [], entity: null };
            case "sonoff_device_hub/get_blueprint_lifecycle":
              if (fixture.failReadback && !fixture.imported) throw Error("Unavailable");
              return {
                imported: fixture.imported, path: fixture.imported ? "sonoff/average.yaml" : null,
                source_url: "https://example.test/blueprint.yaml", remove_in_settings: false,
                installed_version: fixture.imported ? "1.0.0" : null,
                available_version: "1.0.0", update_available: false,
              };
            case "sonoff_device_hub/prepare_blueprint":
              fixture.prepareCount += 1;
              if (fixture.inUse) throw { code: "blueprint_in_use" };
              return { plan_id: "a".repeat(32), action: "remove", version: "1.0.0" };
            case "sonoff_device_hub/approve_blueprint":
              fixture.approvals.push(message);
              fixture.imported = false;
              return { state: "succeeded", error: null };
            case "sonoff_device_hub/get_quirk":
              return { quirk: fixture.quirk };
            case "sonoff_device_hub/prepare_quirk":
              fixture.quirkRequests.push(message);
              if (fixture.quirkError) throw { code: fixture.quirkError };
              fixture.quirkAction = message.action;
              return {
                plan_id: "b".repeat(32), action: message.action, version: fixture.quirkPlanVersion,
                restart_required: true,
                backup: message.action === "install" ? { source: "local.py", destination: "local.back" } : null,
              };
            case "sonoff_device_hub/approve_quirk":
              fixture.quirkRequests.push(message);
              if (fixture.holdApproval) await new Promise(resolve => { fixture.finishApproval = resolve; });
              fixture.quirk.installed_version = fixture.quirkAction === "remove" ? null : fixture.quirkPlanVersion;
              if (fixture.quirkAction === "update") fixture.quirk.update_available = false;
              return { quirk: fixture.quirk, restart_required: true };
            default:
              return { items: [], next_cursor: null, inventory_revision: "fixture", catalog_revision: 3 };
          }
        },
      };
    });
    await page.getByRole("heading", { name: "My Devices", exact: true }).waitFor();
    await page.getByRole("button", { name: "All 1", pressed: true }).waitFor();
    await page.getByRole("button", { name: "Updates 1" }).waitFor();
    await page.getByRole("button", { name: "Supported Devices", exact: true }).click();
    await page.getByText("1 model · 1 update available", { exact: true }).waitFor();
    await page.getByRole("button", { name: /TEST-PANEL.*Update available/ }).waitFor();
    await page.getByRole("button", { name: "Back to My Devices", exact: true }).click();
    await page.getByRole("button", { name: /TEST-PANEL/ }).click();
    await page.getByRole("button", { name: "Back to My Devices", exact: true }).waitFor();
    await page.getByRole("heading", { name: /Recommended Automations.*Blueprint/ }).waitFor();
    assert.deepEqual(await page.locator(".detail-groups section").evaluateAll(
      (groups) => groups.map((group) => group.getAttribute("aria-label"))),
      ["Device Enhancements", "Recommended Automations"]);
    const imported = page.getByText("Imported", { exact: true });
    await imported.waitFor();
    assert.equal(await imported.locator('ha-icon[icon="mdi:check"]').count(), 1);
    const deleteButton = page.getByRole("button", { name: "Delete", exact: true });
    await deleteButton.click();
    assert.equal(await page.evaluate(() => window.blueprintFixture.prepareCount), 0);
    confirmDelete = true;
    await deleteButton.click();
    await page.getByText("This blueprint is used by one or more automations.", { exact: false }).waitFor();
    assert.equal(await page.evaluate(() => window.blueprintFixture.approvals.length), 0);
    await page.evaluate(() => { window.blueprintFixture.inUse = false; });
    await deleteButton.click();
    await page.getByRole("button", { name: "Import", exact: true }).waitFor();
    assert.equal(await deleteButton.count(), 0);
    const open = page.getByRole("link", { name: "Remote temperature average", exact: true });
    assert.equal(await open.count(), 0);
    await page.getByText("Remote temperature average", { exact: true }).waitFor();
    assert.deepEqual(await page.evaluate(() => window.blueprintFixture.approvals), [{
      type: "sonoff_device_hub/approve_blueprint", plan_id: "a".repeat(32), idempotency_key: "a".repeat(32),
    }]);
    // HA can recreate the panel after either cancelling or confirming its import dialog.
    const importButton = page.getByRole("button", { name: "Import", exact: true });
    for (const confirmed of [false, true]) {
      await importButton.click();
      assert.equal(new URL(page.url()).searchParams.get("blueprint_url"), "https://example.test/blueprint.yaml");
      await page.goBack();
      await page.evaluate((imported) => {
        window.blueprintFixture.imported = imported;
        const previous = document.querySelector("sonoff-device-hub");
        const next = document.createElement("sonoff-device-hub");
        next.hass = previous.hass;
        previous.replaceWith(next);
      }, confirmed);
      await (confirmed ? open : importButton).waitFor();
      assert.equal(await open.count(), Number(confirmed));
    }
    await open.press("Enter");
    assert.equal(new URL(page.url()).searchParams.get("search"), "sonoff/average.yaml");
    await page.goBack();
    await page.evaluate(() => window.dispatchEvent(new CustomEvent("location-changed")));
    await open.waitFor();
    await page.getByRole("heading", { name: /Device Enhancements.*ZHA Quirk/ }).waitFor();
    const restart = page.getByText("Restart Home Assistant to apply the changes.", { exact: true });
    const uninstall = page.getByRole("button", { name: "Uninstall", exact: true });
    confirmDelete = false;
    await uninstall.click();
    assert.equal(dialogMessages.at(-1), "Uninstall the ZHA Quirk for TEST-PANEL?");
    assert.equal(await restart.count(), 0);
    assert.deepEqual(await page.evaluate(() => window.blueprintFixture.quirkRequests), []);
    confirmDelete = true;
    await page.evaluate(() => { window.blueprintFixture.holdApproval = true; });
    await uninstall.click();
    await page.waitForFunction(() => !!window.blueprintFixture.finishApproval);
    await page.evaluate(() => {
      window.blueprintFixture.holdApproval = false;
      window.blueprintFixture.finishApproval();
    });
    await page.getByRole("button", { name: "Install", exact: true }).waitFor();
    await restart.waitFor();
    assert.equal(await uninstall.count(), 0);
    assert.deepEqual(await page.evaluate(() => window.blueprintFixture.quirkRequests), [
      { type: "sonoff_device_hub/prepare_quirk", action: "remove", device_id: "dev-1" },
      { type: "sonoff_device_hub/approve_quirk", plan_id: "b".repeat(32), device_id: "dev-1" },
    ]);
    await reloadHub(page);
    await restart.waitFor();
    await page.getByRole("button", { name: "Back to My Devices", exact: true }).click();
    await page.getByRole("button", { name: /TEST-PANEL/ }).click();
    const install = page.getByRole("button", { name: "Install", exact: true });
    await install.waitFor();
    assert.equal(await restart.count(), 0);
    confirmDelete = false;
    await install.click();
    assert.equal(dialogMessages.at(-1), "Install the ZHA Quirk for TEST-PANEL 1.0.0?");
    assert.equal(await page.evaluate(() => window.blueprintFixture.quirkRequests.length), 2);
    confirmDelete = true;
    await page.evaluate(() => { window.blueprintFixture.quirkPlanVersion = "1.0.1"; });
    await install.click();
    await page.getByText("The Quirk operation could not be completed.").waitFor();
    assert.equal(await restart.count(), 0);
    assert.equal(await page.evaluate(() => window.blueprintFixture.quirkRequests.length), 3);
    await page.evaluate(() => { window.blueprintFixture.quirkPlanVersion = "1.0.0"; });
    await install.click();
    await install.click({ trial: true });
    assert.equal(dialogMessages.at(-1), "Back up local.py → local.back?");
    assert.equal(await restart.count(), 0);
    assert.equal(await page.evaluate(() => window.blueprintFixture.quirkRequests.length), 4);
    confirmBackup = true;
    await install.click();
    await uninstall.waitFor();
    await restart.waitFor();
    assert.deepEqual(await page.evaluate(() => window.blueprintFixture.quirkRequests.slice(-2)), [
      { type: "sonoff_device_hub/prepare_quirk", action: "install", device_id: "dev-1" },
      { type: "sonoff_device_hub/approve_quirk", plan_id: "b".repeat(32), device_id: "dev-1" },
    ]);
    await page.evaluate(() => {
      const fixture = window.blueprintFixture;
      fixture.quirk.installed_version = "1.0.0";
      fixture.quirk.available_version = "1.0.1";
      fixture.quirk.update_available = true;
      fixture.quirkPlanVersion = "1.0.1";
      fixture.quirk.state = "idle";
    });
    await page.getByRole("button", { name: "Back to My Devices", exact: true }).click();
    await page.getByRole("button", { name: /TEST-PANEL/ }).click();
    const update = page.getByRole("button", { name: "Update", exact: true });
    await page.locator(".detail-groups .update").filter({ hasText: "Update available" }).waitFor();
    assert.equal(await restart.count(), 0);
    confirmDelete = false;
    await update.click();
    assert.equal(dialogMessages.at(-1), "Update the ZHA Quirk for TEST-PANEL 1.0.1?");
    assert.equal(await page.evaluate(() => window.blueprintFixture.quirkRequests.length), 6);
    confirmDelete = true;
    await update.click();
    await page.getByRole("button", { name: "Uninstall", exact: true }).waitFor();
    assert.equal(await update.count(), 0);
    await restart.waitFor();
    assert.deepEqual(await page.evaluate(() => window.blueprintFixture.quirkRequests.slice(-2)), [
      { type: "sonoff_device_hub/prepare_quirk", action: "update", device_id: "dev-1" },
      { type: "sonoff_device_hub/approve_quirk", plan_id: "b".repeat(32), device_id: "dev-1" },
    ]);
    await page.getByRole("button", { name: "Back to My Devices", exact: true }).click();
    await page.evaluate(() => {
      window.blueprintFixture.quirk.installed_version = null;
      window.blueprintFixture.quirkError = "quirks_restart_required";
    });
    await page.getByRole("button", { name: /TEST-PANEL/ }).click();
    await install.click();
    await page.getByText(/Restart Home Assistant, then Install again/).waitFor();
    assert.equal(await restart.count(), 0);
    // A confirmed deletion must never be repeated when only the follow-up read failed.
    await page.evaluate(() => { window.blueprintFixture.failReadback = true; });
    confirmDelete = true;
    await deleteButton.click();
    await page.getByText("Status unavailable").waitFor();
    assert.equal(await deleteButton.count(), 0);
    assert.equal(await open.count(), 0);
    assert.equal(await page.getByText("The blueprint operation could not be completed.").count(), 0);
    await page.evaluate(() => { window.blueprintFixture.failReadback = false; });
    await page.getByRole("button", { name: "Retry" }).click();
    await importButton.waitFor();
    assert.equal(await page.evaluate(() => window.blueprintFixture.approvals.length), 2);
    await page.getByRole("button", { name: "Back to My Devices", exact: true }).click();
    await page.getByRole("heading", { name: "My Devices", exact: true }).waitFor();
  } finally {
    await browser.close();
  }
});

test("Dashboard card lifecycle stays on the device and handles external, failed and YAML installs", async () => {
  const browser = await launchBrowser();
  try {
    const page = await browser.newPage();
    page.on("dialog", (dialog) => dialog.accept());
    await page.setContent("<sonoff-device-hub></sonoff-device-hub>");
    await page.addScriptTag({ path: panelPath, type: "module" });
    await page.evaluate(() => {
      const panel = document.querySelector("sonoff-device-hub");
      const pageOf = (items) => ({ items, next_cursor: null, inventory_revision: "fixture", catalog_revision: 1 });
      const connection = Object.assign(new EventTarget(), { connected: true });
      const state = { card: "external", failure: true };
      window.dashboardFixture = state;
      panel.hass = {
        connection,
        callWS: async (message) => {
          if (message.type === "sonoff_device_hub/compare_extension_updates") return { compared: true, update_revision: 0 };
          switch (message.type) {
            case "sonoff_device_hub/get_overview": return {
              catalog: { revision: 1, freshness: "fresh", outcome: "updated", last_checked_at: null, generated_at: null, safe_error: null, },
              update_revision: 0, items: [{
              id: "fixture-mqtt", name: "Bedroom valve", model: "TEST-VALVE", integration: "mqtt",
              state: "compatible", reasons: [], compatible_count: 1,
            }], next_cursor: null, inventory_revision: "fixture", catalog_revision: 1,
            };
            case "sonoff_device_hub/list_dashboard_cards": return {
              items: [{
                id: "fixture-card", title: "Fixture schedule", element: "fixture-card",
                author: "Fixture author", repository: "", source: "extensions", state: state.card,
                installed_version: "1.0.0", available_version: "1.0.0",
                candidate_tag: state.card === "available" ? "v1" : null,
                candidate_digest: state.card === "available" ? "a".repeat(64) : null,
                installed_tag: "v1.0.0", previous_url: null, withdrawn: false,
                owned: state.card === "yaml_pending",
                resource_url: state.card === "yaml_pending" ? "/sonoff_device_hub_cards/fixture-card/fixture-card.js" : null,
              }],
              entity: "climate.bedroom_valve",
            };
            case "sonoff_device_hub/install_dashboard_card":
              if (state.failure) throw new Error("Fixture download failure");
              if (message.sha256 !== "a".repeat(64) || message.device_id !== "fixture-mqtt") {
                throw new Error("Lost reviewed release binding");
              }
              state.card = "yaml_pending";
              return { success: true };
            case "sonoff_device_hub/get_quirk": return { quirk: null };
            default: return pageOf([]);
          }
        },
      };
    });
    await page.getByRole("button", { name: /Bedroom valve/ }).click();
    await page.getByText("This card is already managed outside Hub.").waitFor();
    assert.equal(await page.getByRole("link", { name: /fixture\/cards|github.com/ }).count(), 0);
    assert.equal(await page.getByText("1.0.0", { exact: true }).count(), 1);
    assert.equal(await page.getByRole("button", { name: "Install", exact: true }).count(), 0);
    await page.getByRole("button", { name: "Back to My Devices" }).click();
    await page.evaluate(() => { window.dashboardFixture.card = "available"; });
    await page.getByRole("button", { name: /Bedroom valve/ }).click();
    await page.getByRole("button", { name: "Install", exact: true }).click();
    await page.getByRole("status").getByText("The card operation could not be completed.").waitFor();
    await page.evaluate(() => { window.dashboardFixture.failure = false; });
    await page.getByRole("button", { name: "Install", exact: true }).click();
    await page.getByText(/Add this module under lovelace.resources/).waitFor();
    assert.match(await page.locator("pre").innerText(), /type: module/);
  } finally {
    await browser.close();
  }
});

test("Local ZIP keeps UTC timestamps, offers only newer versions and encodes the import URL", async () => {
  const built = "2026-12-18 07:30:42 UTC";
  for (const [zone, language] of [["America/Los_Angeles", "en"], ["Asia/Shanghai", "zh-CN"]]) {
    const browser = await launchBrowser();
    try {
      const page = await (await browser.newContext({ timezoneId: zone, locale: language })).newPage();
      // A real origin lets the official import helper use history.pushState.
      await page.route("http://127.0.0.1:18123/**", (route) => route.fulfill({
        status: 200, contentType: "text/html", body: "<sonoff-device-hub></sonoff-device-hub>",
      }));
      await page.goto("http://127.0.0.1:18123/sonoff-device-hub");
      await page.addScriptTag({ path: panelPath, type: "module" });
      await page.evaluate(() => {
        const state = {
          mode: "bundled", uploadOk: true, saved: null, cancelled: null,
          digest: null, imported: null, built: null,
        };
        window.packageSourceTest = state;
        const snapshot = () => ({
          revision: 3, freshness: "fresh", last_checked_at: null, generated_at: null, outcome: "updated",
          safe_error: null, source_mode: state.mode, developer: true, built_at: state.mode === "package" ? state.built : null,
          imported_at: state.imported, package_digest: state.digest, package_built_at: state.built,
          active_digest: state.mode === "package" ? state.digest : "b".repeat(64),
        });
        document.querySelector("sonoff-device-hub").hass = {
          language: "en",
          connection: Object.assign(new EventTarget(), { connected: true }),
          fetchWithAuth: async () => ({
            ok: state.uploadOk,
            json: async () => ({
              token: "preview-token", digest: "d".repeat(64), built_at: "2026-12-18T07:30:42Z",
              blueprints: 1, quirks: 2, dashboard: 3,
            }),
          }),
          callWS: async (message) => {
            if (message.type === "sonoff_device_hub/compare_extension_updates") return { compared: true, update_revision: 0 };
            if (message.type === "sonoff_device_hub/get_overview") return {
              catalog: snapshot(), update_revision: 0, items: [], next_cursor: null, inventory_revision: "fixture", catalog_revision: 1,
            };
            if (message.type === "sonoff_device_hub/get_catalog_source") return {
              mode: state.mode, developer: true, allow_install: true,
            };
            if (message.type === "sonoff_device_hub/cancel_package") {
              state.cancelled = message.token;
              return { success: true };
            }
            if (message.type === "sonoff_device_hub/set_catalog_source") {
              if (message.mode === "package" && message.token && message.token !== "preview-token") throw { code: "package_expired" };
              if (message.mode === "package" && !message.token && (!state.digest || message.digest !== state.digest)) throw { code: "package_expired" };
              if (message.mode === "package" && message.token) {
                state.digest = "d".repeat(64);
                state.imported = "2026-12-18T07:35:16Z";
                state.built = "2026-12-18T07:30:42Z";
              }
              state.saved = message;
              state.mode = message.mode;
              return snapshot();
            }
            if (message.type === "sonoff_device_hub/package_blueprint") {
              const expected = window.packageSourceTest.mode === "package" ? "d".repeat(64) : "b".repeat(64);
              if (message.digest !== expected) throw { code: "package_expired" };
              return { url: "http://127.0.0.1:18123/local/sonoff_device_hub/blueprints/door window.yaml" };
            }
            if (message.type === "sonoff_device_hub/prepare_quirk") return {
              plan_id: "a".repeat(32), action: "update", version: state.quirk.available_version,
              restart_required: true, backup: null,
            };
            if (message.type === "sonoff_device_hub/approve_quirk") {
              state.approvals = (state.approvals ?? 0) + 1;
              state.quirk = { ...state.quirk, installed_version: state.quirk.available_version, update_available: false };
              return { quirk: state.quirk, restart_required: state.approvals === 2 };
            }
            return { items: [], next_cursor: null, inventory_revision: "fixture", catalog_revision: 3 };
          },
        };
      });
      const open = async () => {
        await page.getByRole("button", { name: "More actions" }).click();
        await page.getByRole("menuitem", { name: "Catalog source" }).click();
      };
      await open();
      await page.getByText(`Built · Unknown`).waitFor();
      await page.getByRole("radio", { name: "Local ZIP" }).check();
      assert.equal(await page.getByRole("checkbox", { name: "Allow installation from this source" }).count(), 0);
      assert.equal(await page.getByRole("button", { name: "Cancel" }).count(), 0);
      await page.evaluate(() => { window.packageSourceTest.uploadOk = false; });
      await page.getByLabel("Extension ZIP").setInputFiles({
        name: "renamed-earlier.zip", mimeType: "application/zip", buffer: Buffer.from("bad"),
      });
      await page.getByText("Cannot read this ZIP.").waitFor();
      await page.evaluate(() => { window.packageSourceTest.uploadOk = true; });
      await page.getByLabel("Extension ZIP").setInputFiles({
        name: "renamed-earlier.zip", mimeType: "application/zip", buffer: Buffer.from("zip-bytes"),
      });
      await page.getByText(built).waitFor();
      await page.getByText("Only use trusted packages.").waitFor();
      assert.equal(await page.getByRole("button", { name: "Cancel" }).count(), 0);
      // Leaving Catalog source drops the uncommitted preview and its token.
      await page.getByRole("button", { name: "Back to My Devices", exact: true }).click();
      await page.waitForFunction(() => window.packageSourceTest.cancelled === "preview-token");
      await open();
      await page.getByRole("heading", { name: "Catalog source", level: 1 }).waitFor();
      await page.getByRole("radio", { name: "Local ZIP" }).check();
      assert.equal(await page.getByText("Only use trusted packages.").count(), 0);
      assert.equal(await page.getByRole("button", { name: "Activate package" }).count(), 0);
      await page.evaluate(() => { window.packageSourceTest.cancelled = null; });
      await page.getByLabel("Extension ZIP").setInputFiles({
        name: "renamed-earlier.zip", mimeType: "application/zip", buffer: Buffer.from("zip-bytes"),
      });
      await page.getByText("Only use trusted packages.").waitFor();
      await page.getByRole("radio", { name: "Bundled catalog" }).check();
      await page.waitForFunction(() => window.packageSourceTest.cancelled === "preview-token");
      await page.getByRole("radio", { name: "Local ZIP" }).check();
      await page.getByLabel("Extension ZIP").setInputFiles({
        name: "renamed-earlier.zip", mimeType: "application/zip", buffer: Buffer.from("zip-bytes"),
      });
      await page.getByRole("button", { name: "Activate package" }).click();
      await page.waitForFunction(() => window.packageSourceTest.mode === "package");
      await page.getByText("Imported · 2026-12-18 07:35:16 UTC").waitFor();
      assert.equal(await page.getByText(built).count(), 1);
      assert.equal(await page.getByRole("button", { name: "Activate package" }).count(), 0);
      await page.getByRole("radio", { name: "Bundled catalog" }).check();
      assert.equal(await page.getByText(/Imported ·/).count(), 0);
      assert.equal(await page.getByText(/Switching away/).count(), 0);
      await page.getByRole("button", { name: "Use bundled catalog" }).click();
      await page.waitForFunction(() => window.packageSourceTest.mode === "bundled");
      await page.getByRole("radio", { name: "Local ZIP" }).check();
      await page.getByText("Imported · 2026-12-18 07:35:16 UTC").waitFor();
      await page.getByRole("button", { name: "Use Local ZIP" }).click();
      await page.waitForFunction(() => window.packageSourceTest.mode === "package" && !window.packageSourceTest.saved.token);
      await page.getByRole("button", { name: "Back to My Devices", exact: true }).click();
      await page.getByRole("button", { name: "More actions" }).click();
      assert.equal(await page.getByRole("menuitem", { name: "Refresh catalog" }).count(), 0);
      await page.getByRole("menuitem", { name: "Catalog source" }).click();
      await page.getByRole("radio", { name: "Local ZIP", checked: true }).waitFor();
      const panel = page.locator("sonoff-device-hub");
      await panel.evaluate((element) => {
        element.page = "detail";
        element.device = { id: "dev", name: "Door", model: "X", integration: "zha", state: "compatible" };
        element.deviceMatches = [{ id: "door", name: "Door link", test_only: false }];
        element.blueprintStatuses = {
          door: {
            source_url: "http://127.0.0.1:18123/local/sonoff_device_hub/blueprints/door window.yaml",
            imported: true, update_available: false, installed_version: "1.0.0", available_version: "1.0.0",
          },
        };
        element.quirk = {
          extension_id: "demo", available_version: "1.0.0", installed_version: "1.0.0", zha_configured: true,
          update_available: false, legacy_installed: false, state: "idle", device_id: "global",
          device_model: "X", operation_id: null, pending_action: null,
        };
        window.packageSourceTest.quirk = element.quirk;
        element.cards = [{
          id: "schedule", title: "Schedule", source: "extensions", owned: true, state: "installed",
          installed_version: "1.0.0", available_version: "1.0.0", update_available: false,
          installed_tag: "1.0.0", candidate_tag: "1.0.0", candidate_digest: null,
        }];
      });
      const groups = panel.locator(".detail-groups");
      const upgrades = groups.getByRole("button", { name: /^(Update|Reinstall)$/ });
      await groups.getByRole("button", { name: "Delete" }).waitFor();
      assert.equal(await groups.getByRole("button", { name: "Uninstall" }).count(), 2);
      assert.equal(await upgrades.count(), 0);
      assert.doesNotMatch(await groups.innerText(), /Update available/);
      // A different package or card digest alone cannot turn a matching version into an update.
      await panel.evaluate(element => {
        element.cards = [{ ...element.cards[0], candidate_digest: "b".repeat(64) }];
      });
      assert.equal(await upgrades.count(), 0);
      const quirk = panel.getByRole("region", { name: "Device Enhancements" });
      const restart = panel.getByText("Restart Home Assistant to apply the changes.", { exact: true });
      // Keep the restart notice tied to actual changes across consecutive approvals.
      for (const approvals of [1, 2, 3]) {
        await panel.evaluate((element, version) => {
          element.quirk = { ...element.quirk, available_version: version, update_available: true };
          window.packageSourceTest.quirk = element.quirk;
        }, "1.0." + approvals);
        page.once("dialog", dialog => dialog.accept());
        await quirk.getByRole("button", { name: "Update", exact: true }).click();
        await page.waitForFunction(count => window.packageSourceTest.approvals === count, approvals);
        await quirk.getByRole("button", { name: "Update" }).waitFor({ state: "hidden" });
        assert.equal(await upgrades.count(), 0);
        assert.equal(await restart.count(), approvals === 1 ? 0 : 1);
      }
      // Local ZIP uses the same Blueprint version gate as every other source.
      const blueprint = panel.getByRole("region", { name: /Recommended Automations/ });
      const update = blueprint.getByRole("button", { name: "Update", exact: true });
      await blueprint.getByRole("button", { name: "Delete", exact: true }).waitFor();
      assert.equal(await update.count(), 0);
      assert.doesNotMatch(await blueprint.innerText(), /Update available/);
      await panel.evaluate((element) => {
        element.blueprintStatuses = {
          door: { ...element.blueprintStatuses.door, available_version: "1.0.1", update_available: true },
        };
        element.cards = [{ ...element.cards[0], available_version: "1.0.1", candidate_tag: "1.0.1",
          candidate_digest: null, update_available: true }];
      });
      await panel.getByRole("region", { name: "Dashboard Cards" })
        .getByRole("button", { name: "Update", exact: true }).waitFor();
      await blueprint.getByText("Update available", { exact: false }).waitFor();
      await update.click();
      await page.waitForFunction(() => window.location.search.includes("blueprint_url="));
      const imported = await page.evaluate(() => new URL(window.location.href).searchParams.get("blueprint_url"));
      assert.equal(imported, "http://127.0.0.1:18123/local/sonoff_device_hub/blueprints/door window.yaml");
    } finally {
      await browser.close();
    }
  }
});

test("dashboard cards show plain-text descriptions and omit an empty line", async () => {
  const browser = await launchBrowser();
  try {
    const page = await browser.newPage();
    await page.setContent("<sonoff-device-hub></sonoff-device-hub>");
    await page.addScriptTag({ path: panelPath, type: "module" });
    await page.evaluate(() => {
      const pageOf = (items) => ({ items, next_cursor: null, inventory_revision: "fixture", catalog_revision: 1 });
      const cards = [
        { id: "plain", title: "Plain card", description: "Show <b>plain</b> text.", element: "plain",
          author: "", repository: "", source: "extensions", state: "available", installed_tag: null,
          candidate_tag: "1.0.0", candidate_digest: null, previous_url: null, resource_url: null,
          owned: false, withdrawn: false },
        { id: "blank", title: "Blank card", description: "", element: "blank",
          author: "", repository: "", source: "extensions", state: "available", installed_tag: null,
          candidate_tag: "1.0.0", candidate_digest: null, previous_url: null, resource_url: null,
          owned: false, withdrawn: false },
        { id: "long", title: "Long card", description: "Long ".repeat(40).trim(), element: "long",
          author: "", repository: "", source: "extensions", state: "available", installed_tag: null,
          candidate_tag: "1.0.0", candidate_digest: null, previous_url: null, resource_url: null,
          owned: false, withdrawn: false },
      ];
      document.querySelector("sonoff-device-hub").hass = {
        locale: { language: "en" }, connection: Object.assign(new EventTarget(), { connected: true }),
        callWS: async (msg) => {
          if (msg.type === "sonoff_device_hub/compare_extension_updates") return { compared: true, update_revision: 0 };
          switch (msg.type) {
            case "sonoff_device_hub/get_overview": return {
              catalog: { revision: 1, freshness: "fresh", outcome: "updated", last_checked_at: null, generated_at: null, safe_error: null, },
              update_revision: 0, items: [{
              id: "fixture", name: "Fixture", model: "TEST-PANEL", integration: "zha",
              state: "compatible", reasons: [], compatible_count: 1,
            }], next_cursor: null, inventory_revision: "fixture", catalog_revision: 1,
            };
            case "sonoff_device_hub/list_dashboard_cards": return { items: cards, entity: null };
            case "sonoff_device_hub/get_quirk": return { quirk: null };
            default: return pageOf([]);
          }
        },
      };
    });
    await page.getByRole("button", { name: /Fixture/ }).click();
    const region = page.getByRole("region", { name: "Dashboard Cards" });
    await region.getByText("Show <b>plain</b> text.").waitFor();
    assert.equal(await region.locator(".card-description b").count(), 0);
    assert.equal(await region.locator(".card-description").count(), 2);
    const blank = region.locator("article.card").filter({ hasText: "Blank card" });
    assert.equal(await blank.locator(".card-description").count(), 0);
    const long = region.locator(".card-description").filter({ hasText: "Long Long" });
    assert.ok(await long.evaluate((node) => node.scrollWidth <= node.clientWidth + 1));
  } finally {
    await browser.close();
  }
});

/** Load a Hub fixture that can open both lists, details, cards and catalog source. */
async function loadNavigationPanel(page, { developer = true, path = "/sonoff-device-hub" } = {}) {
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

test("Hub URLs follow list and detail visits and restore them with browser history", async () => {
  const browser = await launchBrowser();
  try {
    const page = await browser.newPage({ viewport: { width: 900, height: 700 } });
    await loadNavigationPanel(page);
    await page.getByRole("button", { name: /Device 0/ }).waitFor();
    assert.equal(new URL(page.url()).pathname, "/sonoff-device-hub");
    assert.equal(new URL(page.url()).search, "");

    await page.getByRole("button", { name: "Supported Devices", exact: true }).click();
    await page.getByRole("heading", { name: "Supported Devices", level: 1 }).waitFor();
    assert.equal(new URL(page.url()).search, "?view=supported");
    await page.getByRole("button", { name: /TEST-NAV/ }).click();
    await page.getByRole("heading", { name: "TEST-NAV", level: 1 }).waitFor();
    assert.equal(new URL(page.url()).search, "?model=test-nav");

    await page.goBack();
    await page.getByRole("heading", { name: "Supported Devices", level: 1 }).waitFor();
    await page.goBack();
    await page.getByRole("heading", { name: "Sonoff Device Hub" }).waitFor();
    await page.goForward();
    await page.getByRole("heading", { name: "Supported Devices", level: 1 }).waitFor();
    await page.goForward();
    await page.getByRole("heading", { name: "TEST-NAV", level: 1 }).waitFor();

    await page.getByRole("button", { name: "Back to Supported Devices" }).click();
    await page.getByRole("heading", { name: "Supported Devices", level: 1 }).waitFor();
    await page.goForward();
    await page.getByRole("heading", { name: "TEST-NAV", level: 1 }).waitFor();
  } finally {
    await browser.close();
  }
});

test("List filters and scroll stay with each history entry", async () => {
  const browser = await launchBrowser();
  try {
    const page = await browser.newPage({ viewport: { width: 700, height: 280 } });
    await loadNavigationPanel(page);
    const search = page.getByRole("searchbox");
    await page.getByRole("button", { name: /Device 0/ }).waitFor();
    await search.fill("Device 0");
    await page.getByRole("button", { name: "Updates 1" }).click();
    await page.locator(".content").evaluate((el) => { el.scrollTop = 40; });
    await page.getByRole("button", { name: /Device 0/ }).click();
    await page.getByRole("heading", { name: "Device 0", level: 1 }).waitFor();
    await page.goBack();
    await page.getByRole("button", { name: /Device 0/ }).waitFor();
    assert.equal(await search.inputValue(), "Device 0");
    await page.getByRole("button", { name: "Updates 1", pressed: true }).waitFor();

    await page.getByRole("button", { name: "Supported Devices", exact: true }).click();
    await page.getByRole("searchbox").fill("NAV");
    await page.getByRole("button", { name: /TEST-NAV/ }).click();
    await page.getByRole("button", { name: "Back to Supported Devices" }).click();
    assert.equal(await page.getByRole("searchbox").inputValue(), "NAV");
    await page.getByRole("button", { name: "Back to My Devices" }).click();
    assert.equal(await search.inputValue(), "Device 0");
  } finally {
    await browser.close();
  }
});

test("More actions opens global pages and returns to the opener", async () => {
  const browser = await launchBrowser();
  try {
    const page = await browser.newPage();
    await loadNavigationPanel(page);
    await page.getByRole("button", { name: "Supported Devices", exact: true }).click();
    await page.getByRole("searchbox").fill("NAV");
    await page.getByRole("button", { name: "More actions" }).click();
    await page.getByRole("menuitem", { name: "Catalog source" }).click();
    await page.getByRole("heading", { name: "Catalog source", level: 1 }).waitFor();
    assert.equal(new URL(page.url()).search, "?view=source");
    await page.getByRole("button", { name: "Back to Supported Devices" }).click();
    await page.getByRole("heading", { name: "Supported Devices", level: 1 }).waitFor();
    assert.equal(await page.getByRole("searchbox").inputValue(), "NAV");

    await page.getByRole("button", { name: "More actions" }).click();
    await page.getByRole("menuitem", { name: "Manage installed cards" }).click();
    await page.getByRole("heading", { name: "Manage installed cards", level: 1 }).waitFor();
    assert.equal(new URL(page.url()).search, "?view=cards");
    await page.goBack();
    await page.getByRole("heading", { name: "Supported Devices", level: 1 }).waitFor();

    await page.getByRole("button", { name: /TEST-NAV/ }).click();
    await page.getByRole("heading", { name: "TEST-NAV", level: 1 }).waitFor();
    await page.getByRole("button", { name: "More actions" }).click();
    await page.getByRole("menuitem", { name: "Manage installed cards" }).click();
    await page.getByRole("heading", { name: "Manage installed cards", level: 1 }).waitFor();
    await page.getByRole("button", { name: "Back to previous page" }).click();
    await page.getByRole("heading", { name: "TEST-NAV", level: 1 }).waitFor();
  } finally {
    await browser.close();
  }
});

test("Direct Hub URLs, invalid targets and a missing device stay inside the panel", async () => {
  const browser = await launchBrowser();
  try {
    const page = await browser.newPage();
    await loadNavigationPanel(page, { path: "/sonoff-device-hub?device=dev0" });
    await page.getByRole("heading", { name: "Device 0", level: 1 }).waitFor();
    await page.getByRole("button", { name: "Back to My Devices" }).click();
    await page.getByRole("heading", { name: "Sonoff Device Hub" }).waitFor();

    await loadNavigationPanel(page, { path: "/sonoff-device-hub?view=nope&keep=1" });
    await page.getByRole("heading", { name: "Sonoff Device Hub" }).waitFor();
    assert.equal(new URL(page.url()).search, "?keep=1");

    await loadNavigationPanel(page, { path: "/sonoff-device-hub?device=missing" });
    await page.getByText("This device is no longer available in Home Assistant.").waitFor();
    assert.equal(new URL(page.url()).search, "");

    await loadNavigationPanel(page, { developer: false, path: "/sonoff-device-hub?view=source" });
    await page.getByRole("heading", { name: "Sonoff Device Hub" }).waitFor();
    assert.equal(await page.getByRole("heading", { name: "Catalog source" }).count(), 0);

    await loadNavigationPanel(page, { path: "/sonoff-device-hub?view=cards" });
    await page.getByRole("heading", { name: "Manage installed cards", level: 1 }).waitFor();
    await page.getByRole("button", { name: "Back to My Devices" }).click();
    await page.getByRole("heading", { name: "Sonoff Device Hub" }).waitFor();
  } finally {
    await browser.close();
  }
});

test("A late detail response cannot replace the page chosen by history", async () => {
  const browser = await launchBrowser();
  try {
    const page = await browser.newPage();
    await loadNavigationPanel(page);
    await page.getByRole("button", { name: "Supported Devices", exact: true }).click();
    await page.evaluate(() => { window.navFixture.delayDetail = true; });
    await page.getByRole("button", { name: /TEST-NAV/ }).click();
    await page.waitForFunction(() => window.navFixture.resumeDetail);
    await page.goBack();
    await page.getByRole("heading", { name: "Supported Devices", level: 1 }).waitFor();
    await page.evaluate(() => {
      window.navFixture.delayDetail = false;
      window.navFixture.resumeDetail();
    });
    await page.getByRole("heading", { name: "Supported Devices", level: 1 }).waitFor();
    assert.equal(await page.getByRole("heading", { name: "TEST-NAV", level: 1 }).count(), 0);
  } finally {
    await browser.close();
  }
});

test("panel translations match config flow locales and preserve runtime tokens", () => {
  // Compare each shipped language against the English interpolation contract.
  const directory = new URL("../../custom_components/sonoff_device_hub/translations/", import.meta.url);
  const panel = new URL("../../frontend/src/locales/", import.meta.url);
  const files = readdirSync(directory).filter(name => name.endsWith(".json")).sort();
  assert.deepEqual(readdirSync(panel).filter(name => name.endsWith(".json")).sort(), files);
  const english = labelsFor("en");
  const token = /\{[^}]+\}|configuration\.yaml|custom_quirks_path|\bzha\b|lovelace\.resources|\/local\/|\bwww\b/g;
  for (const file of files) {
    const labels = labelsFor(file.slice(0, -5));
    assert.deepEqual(labels, JSON.parse(readFileSync(new URL(file, panel), "utf8")), file);
    if (file !== "en.json") assert.notEqual(labels, english, file);
    assert.deepEqual(Object.keys(labels).sort(), Object.keys(english).sort(), file);
    for (const [key, value] of Object.entries(labels)) {
      const expected = english[key];
      if (typeof expected === "string") {
        assert.ok(value.trim(), `${file} ${key}`);
        assert.deepEqual(value.match(token)?.sort(), expected.match(token)?.sort(), `${file} ${key}`);
      } else {
        // All integer count forms must place the number exactly once.
        const few = ["pl.json", "cs.json", "ru.json"].includes(file);
        assert.deepEqual(Object.keys(value).sort(), few ? ["few", "one", "other"] : ["one", "other"]);
        for (const form of Object.values(value)) assert.deepEqual(form.match(token), ["{count}"], `${file} ${key}`);
      }
    }
  }
});

test("model counts follow each language's integer plural rules", () => {
  // Teens and compound numbers distinguish Czech, Polish and Russian.
  for (const [locale, forms] of [
    ["cs", ["modelů", "model", "modely", "modelů", "modelů", "modelů", "modelů"]],
    ["pl", ["modeli", "model", "modele", "modeli", "modeli", "modeli", "modele"]],
    ["ru", ["моделей", "модель", "модели", "моделей", "моделей", "модель", "модели"]],
  ]) {
    for (const [i, count] of [0, 1, 2, 5, 12, 21, 22].entries()) {
      assert.equal(countLabel(labelsFor(locale), "supportedSummary", count), `${count} ${forms[i]}`);
    }
  }
  assert.equal(labelsFor("pt-PT"), labelsFor("en"));
  assert.equal(labelsFor("zh-Hans-HK"), labelsFor("zh-Hans"));
  assert.equal(labelsFor("zh_TW"), labelsFor("zh-Hant"));
});

test("panel labels follow the HA user language", async () => {
  const browser = await launchBrowser();
  try {
    const page = await browser.newPage();
    await page.setContent("<sonoff-device-hub></sonoff-device-hub>");
    await page.addScriptTag({ path: panelPath, type: "module" });
    // Render both counts on the same panel while switching HA languages.
    const show = (language) => page.evaluate((uiLanguage) => {
      const connection = Object.assign(new EventTarget(), { connected: true });
      document.querySelector("sonoff-device-hub").hass = {
        language: uiLanguage,
        connection,
        callWS: async (message) => {
          if (message.type === "sonoff_device_hub/compare_extension_updates") return { compared: true, update_revision: 0 };

          const items = message.type.endsWith("/get_overview") ? [1, 2].map(count => ({
            id: String(count), name: `Sensor ${count}`, model: "TEST-SENSOR", integration: "zha",
            discovery_token: String(count).repeat(64),
            state: "compatible", compatible_count: count, reasons: ["supported"],
            new_extensions: Array.from({ length: count }, (_, i) => ({ type: "blueprint", id: `sample-${i}` })),
          })) : [];
          return { catalog: { freshness: "fresh", outcome: "updated", last_checked_at: "2026-01-01T00:00:00Z", generated_at: null, safe_error: null, }, update_revision: 0, items, next_cursor: null, inventory_revision: "fixture", catalog_revision: 1 };
        },
      };
    }, language);

    await page.setViewportSize({ width: 320, height: 800 });
    for (const [locale, heading, single, plural] of [
      ["en", "My Devices", "1 new", "2 new"],
      ["de-DE", "Meine Geräte", "1 neu", "2 neu"],
      ["it", "I miei dispositivi", "1 novità", "2 novità"],
      ["fr", "Mes appareils", "1 nouvelle", "2 nouvelles"],
      ["es-ES", "Mis dispositivos", "1 nueva", "2 nuevas"],
      ["pt_BR", "Meus dispositivos", "1 nova", "2 novas"],
      ["cs", "Moje zařízení", "1 nové", "2 nová"],
      ["id", "Perangkat saya", "1 baru", "2 baru"],
      ["ja-JP", "マイデバイス", "新着1件", "新着2件"],
      ["ko", "내 기기", "신규 1개", "신규 2개"],
      ["nl", "Mijn apparaten", "1 nieuw", "2 nieuw"],
      ["pl", "Moje urządzenia", "1 nowe", "2 nowe"],
      ["ru", "Мои устройства", "1 новое", "2 новых"],
      ["th", "อุปกรณ์ของฉัน", "ใหม่ 1 รายการ", "ใหม่ 2 รายการ"],
      ["tr", "Cihazlarım", "1 yeni", "2 yeni"],
      ["vi", "Thiết bị của tôi", "1 mới", "2 mới"],
      ["zh-Hant", "我的裝置", "1 項新增", "2 項新增"],
      ["zh-Hans", "我的设备", "1 项新增", "2 项新增"],
    ]) {
      await show(locale);
      await page.getByRole("heading", { name: heading, exact: true }).waitFor();
      await page.locator(".new-count").nth(1).waitFor();
      assert.deepEqual(await page.locator(".new-count").allInnerTexts(), [single, plural]);
      assert.equal(await page.locator(".content").evaluate(el => el.scrollWidth > el.clientWidth), false, locale);
    }
    await page.getByRole("heading", { name: "我的设备", exact: true }).waitFor();
    await page.getByRole("button", { name: "支持的设备", exact: true }).waitFor();
    await show("zh-CN");
    await page.getByRole("heading", { name: "我的设备", exact: true }).waitFor();
    await show("zh");
    await page.getByRole("heading", { name: "我的裝置", exact: true }).waitFor();
    await show("en");
    await page.getByRole("heading", { name: "My Devices", exact: true }).waitFor();
  } finally {
    await browser.close();
  }
});
