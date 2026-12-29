import assert from "node:assert/strict";
import test from "node:test";

import { launchBrowser, panelPath, reloadHub } from "./common/panel.mjs";
import { loadDiscoveryPanel, waitForIntersections } from "./common/discovery.mjs";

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
