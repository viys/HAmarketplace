import assert from "node:assert/strict";
import test from "node:test";

import { launchBrowser, panelPath } from "./common/panel.mjs";
import { loadDiscoveryPanel } from "./common/discovery.mjs";
import { loadNavigationPanel } from "./common/navigation.mjs";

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

test("Hub page events stay inside the panel while navigation still runs", async () => {
  const browser = await launchBrowser();
  try {
    const page = await browser.newPage({ viewport: { width: 900, height: 700 } });
    await loadNavigationPanel(page);
    await page.getByRole("button", { name: /Device 0/ }).waitFor();
    await page.evaluate(() => {
      window.hubLeaks = [];
      for (const name of ["hub-navigate", "hub-filters", "hub-supported-query", "hub-back", "hub-menu", "hub-menu-open"]) {
        document.addEventListener(name, (event) => window.hubLeaks.push(event.type));
      }
    });

    await page.getByRole("button", { name: "Supported Devices", exact: true }).click();
    await page.getByRole("heading", { name: "Supported Devices", level: 1 }).waitFor();
    await page.getByRole("searchbox").fill("NAV");
    await page.getByRole("button", { name: /TEST-NAV/ }).waitFor();
    await page.getByRole("button", { name: "Back to My Devices" }).click();
    await page.getByRole("heading", { name: "Sonoff Device Hub" }).waitFor();

    await page.getByRole("button", { name: "More actions" }).click();
    await page.getByRole("menuitem", { name: "Manage installed cards" }).click();
    await page.getByRole("heading", { name: "Manage installed cards", level: 1 }).waitFor();
    assert.deepEqual(await page.evaluate(() => window.hubLeaks), []);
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

test("Device list and installed card rows keep a gap between neighbors", async () => {
  const browser = await launchBrowser();
  try {
    const page = await browser.newPage({ viewport: { width: 900, height: 800 } });
    await page.setContent("<style>body { margin: 0 }</style><sonoff-device-hub></sonoff-device-hub>");
    await page.addScriptTag({ path: panelPath, type: "module" });
    await page.evaluate(() => {
      const devices = [
        { id: "a", name: "Bedroom", model: "TEST-GAP", integration: "zha", state: "compatible",
          reasons: ["supported"], compatible_count: 1, update_available: false },
        { id: "b", name: "Hall", model: "TEST-GAP", integration: "mqtt", state: "compatible",
          reasons: ["supported"], compatible_count: 1, update_available: false },
      ];
      document.querySelector("sonoff-device-hub").hass = {
        connection: Object.assign(new EventTarget(), { connected: true }),
        callWS: async (msg) => {
          switch (msg.type) {
            case "sonoff_device_hub/get_overview": return {
              catalog: { freshness: "fresh", outcome: "updated", last_checked_at: null, generated_at: null,
                safe_error: null, source_mode: "bundled", developer: true },
              update_revision: 0, items: devices, next_cursor: null, inventory_revision: "gap", catalog_revision: 1,
            };
            case "sonoff_device_hub/compare_extension_updates": return { compared: true, update_revision: 0 };
            case "sonoff_device_hub/get_catalog_source":
              return { mode: "bundled", developer: true, allow_install: true };
            case "sonoff_device_hub/list_dashboard_cards":
              return { entity: null, items: [
                { id: "one", title: "First card", element: "one", author: "Sonoff", repository: "repo",
                  source: "extensions", state: "installed", installed_tag: "1.0.0", installed_version: "1.0.0",
                  candidate_tag: "1.0.0", candidate_digest: null, previous_url: null, resource_url: null,
                  owned: true, withdrawn: false, update_available: false },
                { id: "two", title: "Second card", element: "two", author: "Sonoff", repository: "repo",
                  source: "extensions", state: "installed", installed_tag: "1.0.0", installed_version: "1.0.0",
                  candidate_tag: "1.0.0", candidate_digest: null, previous_url: null, resource_url: null,
                  owned: true, withdrawn: false, update_available: false },
              ] };
            default: return { items: [], next_cursor: null, inventory_revision: "gap", catalog_revision: 1 };
          }
        },
      };
    });
    await page.getByRole("heading", { name: "My Devices", exact: true }).waitFor();
    const rowGap = () => page.evaluate(() => {
      const rows = [...document.querySelector("sonoff-device-hub").shadowRoot.querySelectorAll(".entries > li")];
      return Math.round(rows[1].getBoundingClientRect().top - rows[0].getBoundingClientRect().bottom);
    });
    assert.ok(await rowGap() >= 8);

    await page.getByRole("button", { name: "More actions" }).click();
    await page.getByRole("menuitem", { name: "Manage installed cards" }).click();
    await page.getByRole("heading", { name: "Manage installed cards", level: 1 }).waitFor();
    const cardGap = await page.evaluate(() => {
      const cards = [...document.querySelector("sonoff-device-hub").shadowRoot.querySelectorAll("hub-installed-cards .card")];
      return Math.round(cards[1].getBoundingClientRect().top - cards[0].getBoundingClientRect().bottom);
    });
    assert.ok(cardGap >= 8);
  } finally {
    await browser.close();
  }
});
