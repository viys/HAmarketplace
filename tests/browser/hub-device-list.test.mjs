import assert from "node:assert/strict";
import test from "node:test";
import { fileURLToPath } from "node:url";

import { chromium } from "../../frontend/node_modules/playwright/index.mjs";

const panelPath = fileURLToPath(
  new URL("../../custom_components/sonoff_device_hub/frontend/panel.js", import.meta.url),
);

function launchBrowser() {
  return chromium.launch({
    args: process.env.CI ? ["--no-sandbox", "--disable-dev-shm-usage"] : [],
  });
}

test("catalog menu switches between URL and pasted JSON, and explains a local refresh", async () => {
  const browser = await launchBrowser();
  try {
    const page = await browser.newPage();
    await page.setContent("<sonoff-device-hub></sonoff-device-hub>");
    await page.addScriptTag({ path: panelPath, type: "module" });
    await page.evaluate(() => {
      const state = { mode: "official", url: "", pasted: "", requests: [] };
      const snapshot = () => ({ revision: 3, freshness: "fresh", last_checked_at: null,
        generated_at: null, outcome: "updated", safe_error: null, source_mode: state.mode });
      window.catalogSourceTest = state;
      document.querySelector("sonoff-device-hub").hass = {
        connection: Object.assign(new EventTarget(), { connected: true }),
        callWS: async (msg) => {
          if (msg.type === "sonoff_device_hub/compare_extension_updates") return { compared: true };
          state.requests.push(msg);
          switch (msg.type) {
            case "sonoff_device_hub/get_status": return { api_version: 1, app_version: "0.4.0", readiness: "ready",
              capabilities: ["status", "catalog", "discovery", "diagnostics"] };
            case "sonoff_device_hub/get_catalog_status": return snapshot();
            case "sonoff_device_hub/refresh_catalog": return { ...snapshot(), safe_error: "local_catalog" };
            case "sonoff_device_hub/get_catalog_source": return {
              mode: state.mode, url: state.url, pasted: state.pasted, allow_install: false };
            case "sonoff_device_hub/set_catalog_source":
              if (msg.mode === "custom" && !msg.allow_fake_ip) {
                await new Promise((resolve) => { state.rejectProxy = resolve; });
                throw Object.assign(new Error("Blocked"), { code: "fake_ip_blocked" });
              }
              if (msg.pasted === "bad") throw Error("invalid_json");
              Object.assign(state, { mode: msg.mode, url: msg.url ?? state.url, pasted: msg.pasted ?? state.pasted });
              return snapshot();
            default: return { items: [], next_cursor: null, inventory_revision: "fixture", catalog_revision: 3 };
          }
        },
      };
    });
    const open = async () => {
      await page.getByRole("button", { name: "More actions" }).click();
      await page.getByRole("menuitem", { name: "Catalog source" }).click();
    };
    await open();
    await page.getByRole("button", { name: "My Devices" }).click();
    await page.getByLabel("Search devices…").waitFor();
    await open();
    await page.getByRole("radio", { name: "Custom URL" }).check();
    const proxy = page.getByRole("checkbox", { name: /Fake-IP DNS/ });
    assert.equal(await proxy.isChecked(), false);
    await proxy.check();
    await page.getByLabel("Catalog URL").fill("https://example.com/catalog.json");
    assert.equal(await proxy.isChecked(), false);
    await page.getByRole("radio", { name: "Official" }).check();
    await page.getByRole("radio", { name: "Custom URL" }).check();
    assert.equal(await page.getByLabel("Catalog URL").inputValue(), "https://example.com/catalog.json");
    await page.getByRole("button", { name: "Use Custom URL" }).click();
    await page.waitForFunction(() => !!window.catalogSourceTest.rejectProxy);
    assert.equal(await page.getByLabel("Catalog URL").isDisabled(), true);
    await page.evaluate(() => window.catalogSourceTest.rejectProxy());
    const hint = page.getByText(/Fake-IP detected/);
    await hint.waitFor();
    assert.equal(await page.evaluate(() => window.catalogSourceTest.mode), "official");
    await proxy.check();
    await hint.waitFor({ state: "hidden" });
    await page.getByRole("button", { name: "Use Custom URL" }).click();
    await page.waitForFunction(() => window.catalogSourceTest.mode === "custom");
    assert.equal(await page.evaluate(() => window.catalogSourceTest.requests.find(
      (msg) => msg.type === "sonoff_device_hub/set_catalog_source").allow_fake_ip), false);
    assert.equal(await page.getByRole("button", { name: "Use Custom URL" }).count(), 0);
    assert.equal(await page.getByLabel("Catalog URL").inputValue(), "https://example.com/catalog.json");
    await open();
    await page.getByRole("radio", { name: "Paste JSON" }).check();
    await page.getByLabel("Catalog JSON").fill("bad");
    await page.getByRole("button", { name: "Use Paste JSON" }).click();
    await page.getByText("The catalog source could not be saved.", { exact: false }).waitFor();
    assert.equal(await page.evaluate(() => window.catalogSourceTest.mode), "custom");
    const pasted = '{"schema_version":1}';
    await page.getByLabel("Catalog JSON").fill(pasted);
    await page.getByRole("radio", { name: "Custom URL" }).check();
    assert.equal(await page.getByLabel("Catalog URL").inputValue(), "https://example.com/catalog.json");
    await page.getByRole("radio", { name: "Paste JSON" }).check();
    assert.equal(await page.getByLabel("Catalog JSON").inputValue(), pasted);
    await page.getByRole("button", { name: "Use Paste JSON" }).click();
    await page.waitForFunction(() => window.catalogSourceTest.mode === "local");
    assert.equal(await page.getByLabel("Catalog JSON").inputValue(), pasted);
    await page.getByRole("button", { name: "More actions" }).click();
    await page.getByRole("menuitem", { name: "Refresh catalog" }).click();
    await page.getByRole("button", { name: "Update local catalog" }).click();
    await page.getByRole("radio", { name: "Official" }).check();
    await page.getByRole("button", { name: "Use Official" }).click();
    await page.waitForFunction(() => window.catalogSourceTest.mode === "official");
    assert.equal(await page.getByRole("button", { name: "Use Official" }).count(), 0);
    await open();
    await page.getByRole("radio", { name: "Custom URL" }).check();
    assert.equal(await page.getByLabel("Catalog URL").inputValue(), "https://example.com/catalog.json");
    await page.getByRole("radio", { name: "Paste JSON" }).check();
    assert.equal(await page.getByLabel("Catalog JSON").inputValue(), pasted);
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
        language: "zh-CN",
        callWS: (message) => {
          if (message.type === "sonoff_device_hub/compare_extension_updates") return { compared: true };
          if (message.type === "sonoff_device_hub/get_status") {
            return new Promise((resolve, reject) => requests.push({ message, resolve, reject }));
          }
          if (message.type === "sonoff_device_hub/get_catalog_status") {
            if (state.missing) return Promise.resolve({
              revision: null, freshness: "missing", outcome: "error",
              last_checked_at: null, generated_at: null, safe_error: "offline",
            });
            return Promise.resolve({
              revision: 1, freshness: "fresh", outcome: "updated",
              last_checked_at: null, generated_at: null, safe_error: null,
            });
          }
          return Promise.resolve({ items: [], next_cursor: null, inventory_revision: "fixture", catalog_revision: 1 });
        },
      };
    });
    await page.waitForFunction(() => window.hubTest.requests.length === 1);
    assert.deepEqual(await page.evaluate(() => window.hubTest.requests[0].message), {
      type: "sonoff_device_hub/get_status",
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
      requests[2].resolve({
        api_version: 1, app_version: "0.1.0", readiness: "ready",
        capabilities: ["status", "catalog", "discovery", "diagnostics"],
      });
    });
    await page.getByText("v0.1.0", { exact: true }).waitFor();
    await page.getByText("Catalog up to date", { exact: true }).waitFor();
    await page.getByRole("button", { name: "My Devices", exact: true }).waitFor();
    await page.getByText("No eligible SONOFF devices found.", { exact: true }).waitFor();
    assert.equal(await page.getByRole("button", { name: "Blueprints", exact: true }).count(), 0);
    assert.equal(await page.getByRole("button", { name: "ZHA Quirks", exact: true }).count(), 0);
    assert.equal(await page.getByRole("button", { name: "Device Panels", exact: true }).count(), 0);

    await page.evaluate(() => {
      const state = window.hubTest;
      state.missing = true;
      state.connection.connected = false;
      state.connection.dispatchEvent(new Event("disconnected"));
      state.connection.connected = true;
      state.connection.dispatchEvent(new Event("ready"));
      state.requests[3].resolve({
        api_version: 1, app_version: "0.1.0", readiness: "ready",
        capabilities: ["status", "catalog", "discovery", "diagnostics"],
      });
    });
    const catalogFooter = page.locator("footer[data-state=missing]");
    await catalogFooter.waitFor();
    assert.match(await catalogFooter.innerText(), /No verified catalog/);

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
          if (message.type === "sonoff_device_hub/compare_extension_updates") return { compared: true };
          if (message.type === "sonoff_device_hub/get_status") {
            const code = pending.shift();
            if (code) return Promise.reject({ code, message: "starting" });
            return Promise.resolve({
              api_version: 1, app_version: "0.4.1", readiness: "ready",
              capabilities: ["status", "catalog", "discovery", "diagnostics"],
            });
          }
          if (message.type === "sonoff_device_hub/get_catalog_status") {
            return Promise.resolve({
              freshness: "fresh", outcome: "updated", safe_error: null,
              last_checked_at: null, generated_at: null,
            });
          }
          return Promise.resolve({
            items: [], next_cursor: null, inventory_revision: "fixture", catalog_revision: null,
          });
        },
      };
    });
    await page.getByText("Loading Device Hub…").waitFor();
    assert.equal(await page.getByRole("button", { name: "Retry" }).count(), 0);
    await page.getByText("v0.4.1", { exact: true }).waitFor({ timeout: 5000 });
    await page.getByText("Catalog up to date", { exact: true }).waitFor();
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
    await page.setContent("<sonoff-device-hub></sonoff-device-hub>");
    await page.addScriptTag({ path: panelPath, type: "module" });
    await page.evaluate(() => {
      const host = document.querySelector("sonoff-device-hub");
      const connection = Object.assign(new EventTarget(), { connected: true });
      const fixture = {
        imported: true, inUse: true, approvals: [], prepareCount: 0, quirkRequests: [],
        quirkAction: null, quirkPlanVersion: "1.0.0",
        quirk: {
          extension_id: "sonoff.tp-wgzba", installed_version: "1.0.0",
          available_version: "1.0.0", legacy_installed: false, update_available: false,
          device_id: "dev-1", device_model: "TP-WGZBA", state: "idle",
          operation_id: null, pending_action: null,
        },
      };
      window.blueprintFixture = fixture;
      host.hass = {
        connection,
        callWS: async (message) => {
          if (message.type === "sonoff_device_hub/compare_extension_updates") return { compared: true };
          switch (message.type) {
            case "sonoff_device_hub/get_status":
              return { api_version: 1, app_version: "0.1.2", readiness: "ready",
                capabilities: ["status", "catalog", "discovery", "diagnostics"] };
            case "sonoff_device_hub/get_catalog_status":
              return { revision: 3, freshness: "fresh", outcome: "updated",
                last_checked_at: null, generated_at: null, safe_error: null };
            case "sonoff_device_hub/list_devices":
              return { items: [{
                id: "dev-1", name: "TP-WGZBA", model: "TP-WGZBA", integration: "zha",
                state: "compatible", reasons: ["supported"], compatible_count: 2, update_available: true,
              }], next_cursor: null, inventory_revision: "fixture", catalog_revision: 3 };
            case "sonoff_device_hub/list_supported_devices":
              return { items: [{
                id: "tp-wgzba", manufacturer: "SONOFF", model: "TP-WGZBA", integrations: ["zha"],
                blueprint_count: 1, quirk_count: 1, card_count: 0, extension_count: 2,
                matched_count: 1, matched_device_ids: ["dev-1"], update_available: true,
              }], next_cursor: null, inventory_revision: "fixture", catalog_revision: 3 };
            case "sonoff_device_hub/list_extensions":
              if (message.device_id === "dev-1") {
                return { items: [{
                  id: "sonoff.average-temperature", name: "Remote temperature average",
                  models: ["TP-WGZBA"], publisher: "SONOFF", repository: "sonoff-device-hub-extensions",
                  test_only: false, selection: { version: null, state: "available" },
                }], next_cursor: null, inventory_revision: "fixture", catalog_revision: 3 };
              }
              return { items: [], next_cursor: null, inventory_revision: "fixture", catalog_revision: 3 };
            case "sonoff_device_hub/list_blueprint_installations":
              return { items: fixture.imported ? [{ extension_id: "sonoff.average-temperature" }] : [] };
            case "sonoff_device_hub/get_blueprint_lifecycle":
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
              fixture.quirkAction = message.action;
              return {
                plan_id: "b".repeat(32), action: message.action, version: fixture.quirkPlanVersion,
                restart_required: true,
                backup: message.action === "install" ? { source: "local.py", destination: "local.back" } : null,
              };
            case "sonoff_device_hub/approve_quirk":
              fixture.quirkRequests.push(message);
              fixture.quirk.installed_version = fixture.quirkAction === "remove" ? null : fixture.quirkPlanVersion;
              if (fixture.quirkAction === "update") fixture.quirk.update_available = false;
              return { quirk: fixture.quirk };
            default:
              return { items: [], next_cursor: null, inventory_revision: "fixture", catalog_revision: 3 };
          }
        },
      };
    });
    await page.getByRole("button", { name: "My Devices", exact: true }).waitFor();
    await page.getByText("1 devices · 1 updates available", { exact: true }).waitFor();
    await page.getByRole("button", { name: "Supported", exact: true }).click();
    await page.getByText("1 models · 1 updates available", { exact: true }).waitFor();
    await page.getByRole("button", { name: /TP-WGZBA.*Update available/ }).waitFor();
    await page.getByRole("button", { name: "My Devices", exact: true }).click();
    await page.getByRole("button", { name: /TP-WGZBA/ }).click();
    await page.getByRole("button", { name: "← My Devices", exact: true }).waitFor();
    await page.getByRole("heading", { name: "Blueprints", exact: true }).waitFor();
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
    assert.deepEqual(await page.evaluate(() => window.blueprintFixture.approvals), [{
      type: "sonoff_device_hub/approve_blueprint", plan_id: "a".repeat(32), idempotency_key: "a".repeat(32),
    }]);
    await page.getByRole("heading", { name: "ZHA Quirks", exact: true }).waitFor();
    const uninstall = page.getByRole("button", { name: "Uninstall", exact: true });
    confirmDelete = false;
    await uninstall.click();
    assert.equal(dialogMessages.at(-1), "Uninstall the ZHA Quirk for TP-WGZBA?");
    assert.deepEqual(await page.evaluate(() => window.blueprintFixture.quirkRequests), []);
    confirmDelete = true;
    await uninstall.click();
    await page.getByRole("button", { name: "Install", exact: true }).waitFor();
    assert.equal(await uninstall.count(), 0);
    assert.deepEqual(await page.evaluate(() => window.blueprintFixture.quirkRequests), [
      { type: "sonoff_device_hub/prepare_quirk", action: "remove", device_id: "dev-1" },
      { type: "sonoff_device_hub/approve_quirk", plan_id: "b".repeat(32), device_id: "dev-1" },
    ]);
    const install = page.getByRole("button", { name: "Install", exact: true });
    confirmDelete = false;
    await install.click();
    assert.equal(dialogMessages.at(-1), "Install the ZHA Quirk for TP-WGZBA 1.0.0?");
    assert.equal(await page.evaluate(() => window.blueprintFixture.quirkRequests.length), 2);
    confirmDelete = true;
    await page.evaluate(() => { window.blueprintFixture.quirkPlanVersion = "1.0.1"; });
    await install.click();
    await page.getByText("The Quirk operation could not be completed.").waitFor();
    assert.equal(await page.evaluate(() => window.blueprintFixture.quirkRequests.length), 3);
    await page.evaluate(() => { window.blueprintFixture.quirkPlanVersion = "1.0.0"; });
    await install.click();
    await install.click({ trial: true });
    assert.equal(dialogMessages.at(-1), "Back up local.py → local.back?");
    assert.equal(await page.evaluate(() => window.blueprintFixture.quirkRequests.length), 4);
    confirmBackup = true;
    await install.click();
    await uninstall.waitFor();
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
    await page.getByRole("button", { name: "← My Devices", exact: true }).click();
    await page.getByRole("button", { name: /TP-WGZBA/ }).click();
    const update = page.getByRole("button", { name: "Update", exact: true });
    confirmDelete = false;
    await update.click();
    assert.equal(dialogMessages.at(-1), "Update the ZHA Quirk for TP-WGZBA 1.0.1?");
    assert.equal(await page.evaluate(() => window.blueprintFixture.quirkRequests.length), 6);
    confirmDelete = true;
    await update.click();
    await page.getByRole("button", { name: "Uninstall", exact: true }).waitFor();
    assert.equal(await update.count(), 0);
    assert.deepEqual(await page.evaluate(() => window.blueprintFixture.quirkRequests.slice(-2)), [
      { type: "sonoff_device_hub/prepare_quirk", action: "update", device_id: "dev-1" },
      { type: "sonoff_device_hub/approve_quirk", plan_id: "b".repeat(32), device_id: "dev-1" },
    ]);
    await page.getByRole("button", { name: "← My Devices", exact: true }).click();
    await page.getByRole("button", { name: "My Devices", exact: true }).waitFor();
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
          if (message.type === "sonoff_device_hub/compare_extension_updates") return { compared: true };
          switch (message.type) {
            case "sonoff_device_hub/get_status": return {
              api_version: 1, app_version: "0.2.0", readiness: "ready",
              capabilities: ["status", "catalog", "discovery", "diagnostics"],
            };
            case "sonoff_device_hub/get_catalog_status": return {
              revision: 1, freshness: "fresh", outcome: "updated", last_checked_at: null, generated_at: null, safe_error: null,
            };
            case "sonoff_device_hub/list_devices": return pageOf([{
              id: "fixture-mqtt", name: "Bedroom valve", model: "TRV-ZBL", integration: "mqtt",
              state: "compatible", reasons: [], compatible_count: 1,
            }]);
            case "sonoff_device_hub/list_dashboard_cards": return {
              items: [{
                id: "fixture-card", title: "Fixture schedule", element: "fixture-card",
                author: "Fixture author", repository: "fixture/cards", source: "github_release", state: state.card,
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
    const repository = page.getByRole("link", { name: "fixture/cards" });
    assert.equal(await repository.getAttribute("href"), "https://github.com/fixture/cards");
    assert.equal(await page.getByText("v1.0.0", { exact: true }).count(), 0);
    assert.equal(await page.getByText("1.0.0", { exact: true }).count(), 1);
    assert.equal(await page.getByRole("button", { name: "Install", exact: true }).count(), 0);
    await page.getByRole("button", { name: "← My Devices" }).click();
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

test("local ZIP keeps UTC text across time zones and encodes the official import URL", async () => {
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
      await page.evaluate((uiLanguage) => {
        const state = {
          mode: "official", uploadOk: true, saved: null, cancelled: null,
          digest: null, imported: null, built: null,
        };
        window.packageSourceTest = state;
        const snapshot = () => ({
          revision: 3, freshness: "fresh", last_checked_at: null, generated_at: null, outcome: "updated",
          safe_error: null, source_mode: state.mode, built_at: state.mode === "package" ? state.built : null,
          imported_at: state.imported, package_digest: state.digest, package_built_at: state.built,
        });
        document.querySelector("sonoff-device-hub").hass = {
          language: uiLanguage,
          connection: Object.assign(new EventTarget(), { connected: true }),
          fetchWithAuth: async () => ({
            ok: state.uploadOk,
            json: async () => ({
              token: "preview-token", digest: "d".repeat(64), built_at: "2026-12-18T07:30:42Z",
              blueprints: 1, quirks: 2, dashboard: 3,
            }),
          }),
          callWS: async (message) => {
            if (message.type === "sonoff_device_hub/compare_extension_updates") return { compared: true };
            if (message.type === "sonoff_device_hub/get_status") return {
              api_version: 1, app_version: "0.4.0", readiness: "ready",
              capabilities: ["status", "catalog", "discovery", "diagnostics"],
            };
            if (message.type === "sonoff_device_hub/get_catalog_status") return snapshot();
            if (message.type === "sonoff_device_hub/get_catalog_source") return {
              mode: state.mode, url: "", pasted: "", allow_install: state.mode !== "custom",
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
              if (message.digest !== "d".repeat(64)) throw { code: "package_expired" };
              return { url: "http://127.0.0.1:18123/local/sonoff_device_hub/blueprints/door window.yaml" };
            }
            return { items: [], next_cursor: null, inventory_revision: "fixture", catalog_revision: 3 };
          },
        };
      }, language);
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
      await page.getByRole("radio", { name: "Official" }).check();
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
      await page.getByRole("radio", { name: "Official" }).check();
      assert.equal(await page.getByText(/Imported ·/).count(), 0);
      assert.equal(await page.getByText(/Switching away/).count(), 0);
      await page.getByRole("button", { name: "Use Official" }).waitFor();
      await page.getByRole("button", { name: "Cancel" }).click();
      await page.getByRole("group", { name: "Catalog source" }).waitFor();
      await page.getByText("Imported · 2026-12-18 07:35:16 UTC").waitFor();
      assert.equal(await page.getByRole("button", { name: "My Devices", exact: true }).count(), 0);
      await page.getByRole("radio", { name: "Official" }).check();
      await page.getByRole("button", { name: "Use Official" }).click();
      await page.waitForFunction(() => window.packageSourceTest.mode === "official");
      await page.getByRole("radio", { name: "Local ZIP" }).check();
      await page.getByText("Imported · 2026-12-18 07:35:16 UTC").waitFor();
      await page.getByRole("button", { name: "Use Local ZIP" }).click();
      await page.waitForFunction(() => window.packageSourceTest.mode === "package" && !window.packageSourceTest.saved.token);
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
          extension_id: "demo", available_version: "1.0.0", installed_version: "1.0.0",
          update_available: false, legacy_installed: false, state: "idle", device_id: "global",
          device_model: "X", operation_id: null, pending_action: null,
        };
        element.quirkPlan = undefined;
      });
      await page.getByRole("button", { name: "Reinstall", exact: true }).waitFor();
      await panel.evaluate((element) => {
        element.quirkPlan = {
          plan_id: "a".repeat(32), action: "update", version: "1.0.0", restart_required: true, backup: null,
        };
      });
      await page.getByText("Restart Home Assistant after confirming so ZHA loads this Quirk.").waitFor();
      await page.getByRole("button", { name: "Update", exact: true }).click();
      await page.waitForFunction(() => window.location.search.includes("blueprint_url="));
      const imported = await page.evaluate(() => new URL(window.location.href).searchParams.get("blueprint_url"));
      assert.equal(imported, "http://127.0.0.1:18123/local/sonoff_device_hub/blueprints/door window.yaml");
    } finally {
      await browser.close();
    }
  }
});
