import assert from "node:assert/strict";
import test from "node:test";

import { launchBrowser, panelPath } from "./common/panel.mjs";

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
