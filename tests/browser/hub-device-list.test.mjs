import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { launchBrowser, panelPath, reloadHub } from "./common/panel.mjs";
import { loadDiscoveryPanel } from "./common/discovery.mjs";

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
