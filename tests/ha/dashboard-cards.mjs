/** Exercise a packaged Hub and native Dashboard resources in disposable Home Assistant. */
import assert from "node:assert/strict";
import { randomBytes, createHash } from "node:crypto";
import { writeFile } from "node:fs/promises";
import { join } from "node:path";
import { chromium } from "../../frontend/node_modules/playwright/index.mjs";
import { isolatedHA } from "./isolated-ha.mjs";

const [name, port, mode, stage] = process.argv.slice(2);
assert.ok(mode === "storage" || mode === "yaml");
const ha = isolatedHA(name, "dashboard-card-acceptance", port);
const domain = "sonoff_device_hub";
const deviceId = "one";
const pass = randomBytes(20).toString("hex");
await ha.waitFor(async () => (await fetch(ha.origin + "/manifest.json", {
  signal: AbortSignal.timeout(1500),
})).ok, "HA onboarding", 180);
const user = await ha.http("/api/onboarding/users", { method: "POST", body: {
  name: "Dashboard fixture", username: "fixture-admin", password: pass, client_id: ha.origin + "/", language: "en",
} });
const token = (await ha.exchange(user.auth_code)).access_token;
for (const step of ["core_config", "analytics", "integration"]) {
  await ha.http("/api/onboarding/" + step, {
    method: "POST", token, body: { client_id: ha.origin + "/", redirect_uri: ha.origin + "/" },
  });
}
const admin = await ha.socket(token);
await ha.waitFor(async () => (await admin.raw("dashboard_card_fixture/control", { revision: 1, bad: false })).success,
  "fixture transport registration");
const form = await ha.http("/api/config/config_entries/flow", { method: "POST", token, body: { handler: domain } });
const created = form.type === "create_entry" ? form : await ha.http("/api/config/config_entries/flow/" + form.flow_id, {
  method: "POST", token, body: {},
});
assert.equal(created.type, "create_entry");

/** Wait for verified catalog data before exercising the card-only device. */
async function readCard(id = deviceId) {
  const { items } = await admin.send(domain + "/list_dashboard_cards", { device_id: id });
  assert.equal(items.length, 1);
  return items[0];
}

/** Update a fixture-owned YAML include and use HA's native reload service. */
async function yamlResources(url) {
  const filename = join(stage, "dashboard-resources.yaml");
  const content = url ? `- url: ${url}\n  type: module\n` : "[]\n";
  await writeFile(filename, content);
  ha.docker("cp", filename, name + ":/config/dashboard-resources.yaml");
  await admin.send("call_service", { domain: "lovelace", service: "reload_resources" });
}

try {
  await ha.waitFor(async () => Boolean((await readCard()).id), "Dashboard catalog");
  const { items } = await admin.send(domain + "/list_devices");
  assert.deepEqual(items.map((item) => [item.id, item.compatible_count]), [["one", 1], ["two", 1]]);
  const listed = await readCard();
  const cardId = listed.id;
  assert.equal(listed.state, "available");
  assert.equal(listed.candidate_digest, null);
  const firstTag = listed.available_version;
  const nextTag = (Number(firstTag.split(".")[0]) + 1) + ".0.0";
  // Bind every install to the candidate the administrator actually reviewed.
  const install = (candidate, sha256) => admin.send(domain + "/install_dashboard_card", {
    device_id: deviceId, card_id: cardId, selection: candidate.candidate_key, ...(sha256 ? { sha256 } : {}),
  });

  const ordinary = await admin.send("config/auth/create", { name: "Ordinary", group_ids: ["system-users"] });
  await admin.send("config/auth_provider/homeassistant/create", {
    user_id: ordinary.user.id, username: "ordinary", password: pass,
  });
  const nonAdmin = await ha.socket(await ha.login("ordinary", pass));
  try {
    const denied = await nonAdmin.raw(domain + "/install_dashboard_card", {
      device_id: deviceId, card_id: cardId, selection: listed.candidate_key,
    });
    assert.equal(denied.error?.code, "unauthorized");
  } finally {
    nonAdmin.close();
  }

  // Hub resolves module bytes on install.
  await install(listed);
  let installed = await readCard();
  if (mode === "yaml") {
    assert.equal(installed.state, "yaml_pending");
    await yamlResources(installed.resource_url);
    installed = await readCard();
  }
  assert.equal(installed.state, "installed");
  assert.equal(installed.installed_tag, firstTag);
  assert.deepEqual(await readCard("two"), installed);
  const response = await fetch(ha.origin + installed.previous_url);
  assert.equal(response.status, 200);
  const installedDigest = createHash("sha256").update(Buffer.from(await response.arrayBuffer())).digest("hex");
  await install(installed, installedDigest);
  assert.equal((await admin.send("lovelace/resources")).filter(({ url }) => url === installed.previous_url).length, 1);

  if (mode === "storage") {
    const browser = await chromium.launch();
    try {
      const page = await browser.newPage();
      // Exercise only the Hub panel and its resource state, independent of the card UI.
      await page.goto(ha.origin + "/sonoff-device-hub");
      await page.locator('input[name="username"]').fill("fixture-admin");
      await page.locator('input[name="password"]').fill(pass);
      await page.locator('input[name="password"]').press("Enter");
      const panel = page.locator("sonoff-device-hub");
      // Repeated activation keeps the same status filter selected.
      const filters = panel.getByRole("group", { name: "Device filters" });
      const updates = filters.getByRole("tab", { name: "Updates 0" });
      await updates.waitFor();
      // Keep the active indicator level with the HA fields and reserve space for Clear.
      const tools = panel.locator("ha-tab-group, .device-fields .search, .device-fields ha-select");
      const before = await tools.evaluateAll(elements => elements.map(el => el.getBoundingClientRect().toJSON()));
      assert.equal(before.length, 3);
      assert.ok(before.every(rect => Math.abs(rect.bottom - before[0].bottom) <= 1));
      await filters.getByRole("tab", { name: "New 0" }).click();
      await filters.getByRole("button", { name: "Clear filters" }).waitFor();
      assert.deepEqual(await tools.evaluateAll(elements => elements.map(el => el.getBoundingClientRect().toJSON())), before);
      await updates.press("Enter");
      await panel.locator(".entry").waitFor({ state: "hidden" });
      await updates.click();
      await filters.getByRole("tab", { name: "Updates 0", selected: true }).waitFor();
      assert.equal(await filters.getByRole("tab", { selected: true }).count(), 1);
      await filters.getByRole("button", { name: "Clear filters" }).click();
      const all = filters.getByRole("tab", { name: "All 2", selected: true });
      await all.waitFor();
      assert.ok(await all.evaluate(el => el.matches(":focus")));
      await panel.locator(".entry").first().waitFor();
      // Exercise three-digit counts with real HA tabs, then filter down to one match.
      const inventory = await panel.evaluateHandle(el => el.devices);
      await panel.evaluate(el => {
        el.devices = Array.from({ length: 116 }, (_, index) => ({
          ...el.devices[0], id: "fixture-" + index, name: "Fixture " + index, update_available: index < 100,
          new_extensions: [{ type: "blueprint", id: "fixture-blueprint" }],
        }));
      });
      const largeList = filters.getByRole("tab", { name: "All 116", selected: true });
      await largeList.waitFor();
      const query = panel.getByRole("searchbox");
      // The inner input makes room for its clear icon. Compare the field hosts instead.
      const fieldsBefore = await panel.locator(".device-fields").boundingBox();
      await query.fill("Fixture 115");
      await filters.getByRole("tab", { name: "All 1", exact: true }).waitFor();
      assert.deepEqual(await panel.locator(".device-fields").boundingBox(), fieldsBefore);
      await filters.getByRole("button", { name: "Clear filters" }).click();
      await largeList.waitFor();
      // The compact reset must not move the first row or force horizontal page scrolling.
      const desktop = page.viewportSize();
      for (const width of [320, 385, 390, 1024, 1280]) {
        await page.setViewportSize({ width, height: 800 });
        const bar = panel.locator(".device-tools");
        // HA collapses its desktop sidebar asynchronously after a viewport change.
        if (width < 400) await page.waitForFunction(element => element.clientWidth > window.innerWidth * 0.8, await bar.elementHandle());
        await largeList.click({ trial: true });
        assert.ok(await bar.evaluate(el => el.scrollWidth <= el.clientWidth));
        // Check long and short labels on the fixture panel without changing HA preferences.
        for (const language of ["de", "fr", "zh-Hans", "en"]) {
          await panel.evaluate((el, language) => { el.hass = { ...el.hass, language }; }, language);
          const tabs = panel.locator("ha-tab-group");
          await tabs.getByRole("tab").first().click({ trial: true });
          assert.deepEqual(await tabs.locator(".variant-count").allTextContents(), ["116", "100", "116"]);
          assert.ok(await tabs.evaluate(group => {
            const bounds = group.getBoundingClientRect();
            const counts = [...group.querySelectorAll(".variant-count")];
            return counts.length === 3 && counts.every(count => {
              const box = count.getBoundingClientRect();
              return box.width > 0 && box.left >= bounds.left && box.right <= bounds.right;
            });
          }), language + " counts at " + width);
          if (width >= 1024) {
            const field = panel.locator(".device-fields .search");
            const box = await field.boundingBox();
            await query.fill("Fixture 115");
            await tabs.locator(".variant-count").first().filter({ hasText: /^1$/ }).waitFor();
            assert.deepEqual(await field.boundingBox(), box, language + " search at " + width);
            assert.ok((await query.boundingBox()).width >= 60, language + " input at " + width);
            await query.fill("");
          }
        }
        const initial = await bar.boundingBox();
        await filters.getByRole("tab", { name: "New 116" }).click();
        await filters.getByRole("button", { name: "Clear filters" }).waitFor();
        assert.deepEqual(await bar.boundingBox(), initial);
        await filters.getByRole("button", { name: "Clear filters" }).click();
        await largeList.waitFor();
      }
      await panel.evaluate((el, devices) => { el.devices = devices; }, inventory);
      await inventory.dispose();
      await all.waitFor();
      await page.setViewportSize(desktop);
      // Exercise real HA controls on direct entry, before another view can load them.
      const menu = panel.getByRole("button", { name: "More actions" });
      const dots = panel.locator(".menu-toggle svg");
      await dots.waitFor();
      const icon = await dots.boundingBox();
      const button = await menu.boundingBox();
      assert.equal(icon.y + icon.height / 2, button.y + button.height / 2);
      await menu.press("Enter");
      // Keyboard navigation starts once HA has moved focus into the menu.
      await panel.locator("ha-dropdown-item:focus").waitFor();
      await page.keyboard.press("Escape");
      await panel.getByRole("menu").waitFor({ state: "hidden" });
      assert.ok(await menu.evaluate(el => el.matches(":focus")));
      // The HA dropdown owns keyboard selection and outside dismissal.
      await menu.click();
      await panel.getByRole("menuitem", { name: "Download diagnostics" }).waitFor();
      await panel.getByRole("heading", { name: "My Devices" }).click();
      await panel.getByRole("menu").waitFor({ state: "hidden" });
      await menu.press("Enter");
      await panel.locator("ha-dropdown-item:focus").waitFor();
      await page.keyboard.press("ArrowDown");
      await page.keyboard.press("Enter");
      await panel.getByRole("heading", { name: "Manage installed cards" }).waitFor();
      await panel.getByRole("button", { name: "Back to My Devices" }).click();
      const deviceSearch = panel.getByRole("searchbox");
      await deviceSearch.fill("测试");
      await panel.getByRole("button", { name: "Clear", exact: true }).click();
      assert.equal(await deviceSearch.inputValue(), "");
      assert.ok(await deviceSearch.evaluate(el => el.matches(":focus")));
      // The select reports the new integration through its selected event.
      const fields = panel.locator(".device-fields");
      await fields.getByRole("button", { name: /All integrations/ }).click();
      await page.getByRole("menuitem", { name: "Zigbee2MQTT" }).click();
      await fields.getByRole("button", { name: /Zigbee2MQTT/ }).waitFor();
      await panel.getByRole("button", { name: "Clear filters" }).click();
      await fields.getByRole("button", { name: /All integrations/ }).waitFor();
      await panel.getByRole("button", { name: "Supported Devices", exact: true }).click();
      const search = panel.getByRole("searchbox");
      await search.fill("panel");
      await panel.getByRole("button", { name: /TEST-PANEL/ }).click();
      await panel.getByRole("button", { name: "Uninstall", exact: true }).waitFor();
      // Verify expansion on the actual focusable button, including keyboard collapse.
      await panel.evaluate(el => {
        el.catalogDetail = { ...el.catalogDetail, model: ["TEST-PANEL", "TEST-ALIAS"] };
      });
      const hero = panel.locator(".device-hero");
      const show = hero.getByRole("button", { name: "Show all models", expanded: false });
      await show.press("Enter");
      await hero.getByText("TEST-PANEL · TEST-ALIAS", { exact: true }).waitFor();
      await hero.getByRole("button", { name: "Hide models", expanded: true }).press("Space");
      await show.waitFor();
      assert.equal(await hero.locator(".model-aliases").count(), 0);
      // Narrow details put even a single removal action below the description.
      await page.setViewportSize({ width: 320, height: 800 });
      const card = panel.locator(".detail-groups article.card").first();
      await card.locator('ha-icon[icon="mdi:view-dashboard-outline"]').waitFor();
      await card.locator('.installed ha-icon[icon="mdi:check"]').waitFor();
      assert.ok(await card.evaluate(el => el.querySelector(".actions").getBoundingClientRect().top >=
        el.querySelector(".card-meta").parentElement.getBoundingClientRect().bottom));
      await page.setViewportSize(desktop);
      await admin.send("dashboard_card_fixture/control", { revision: 2, bad: true });
      await page.reload();
      await panel.getByRole("button", { name: "Update", exact: true }).waitFor();
      await panel.getByRole("button", { name: "Back to Supported" }).click();
      assert.equal(await search.inputValue(), "panel");
      assert.equal(await panel.locator(".supported-tools .summary").innerText(), "1 model · 1 update available");
      // Exercise HA tab initialization and submission without changing the fixture's catalog.
      await panel.evaluate(el => {
        el.page = "source";
        el.sourceMode = "package";
        el.catalog = { ...el.catalog, source_mode: "bundled", package_digest: null };
      });
      const source = panel.getByRole("form", { name: "Catalog source" });
      const local = source.getByRole("tab", { name: "Local ZIP", selected: true });
      await local.waitFor();
      // Both source labels must fit in equal-width tabs even with the sidebar hidden.
      const sourceTabs = source.getByRole("tab");
      await sourceTabs.first().locator('ha-icon[icon="mdi:package-variant-closed"]').waitFor();
      await local.locator('ha-icon[icon="mdi:folder-zip-outline"]').waitFor();
      for (const width of [desktop.width, 320]) {
        await page.setViewportSize({ width, height: 800 });
        if (width === 320) await page.waitForFunction(el => el.clientWidth > 250, await source.elementHandle());
        await local.click({ trial: true });
        const boxes = await sourceTabs.evaluateAll(tabs => tabs.map(tab => tab.getBoundingClientRect().width));
        assert.equal(boxes.length, 2);
        assert.ok(Math.abs(boxes[0] - boxes[1]) < 1);
        assert.ok(await source.evaluate(form => form.scrollWidth <= form.clientWidth));
      }
      await source.evaluate(form => {
        form.dataset.submits = "0";
        form.addEventListener("submit", event => {
          event.preventDefault();
          event.stopImmediatePropagation();
          form.dataset.submits = String(Number(form.dataset.submits) + 1);
        }, true);
      });
      await panel.evaluate(el => {
        el.packagePreview = { digest: "a".repeat(64), blueprints: 2, quirks: 1, dashboard: 1 };
      });
      await local.click();
      await source.getByRole("alert").waitFor();
      const activate = source.getByRole("button", { name: "Activate package" });
      assert.equal(await source.getAttribute("data-submits"), "0");
      await activate.press("Enter");
      assert.equal(await source.getAttribute("data-submits"), "1");
      await panel.evaluate(el => { el.sourceBusy = true; });
      assert.equal(await source.getByRole("tab", { disabled: true }).count(), 2);
      assert.ok(await activate.isDisabled());
      await panel.evaluate(el => { el.sourceBusy = false; });
      await source.getByRole("tab", { name: "Bundled catalog" }).click();
      await source.locator('input[type="file"]').waitFor({ state: "detached" });
      assert.equal(await source.getAttribute("data-submits"), "1");
    } finally {
      await browser.close();
    }
  } else {
    await admin.send("dashboard_card_fixture/control", { revision: 2, bad: true });
  }

  const upgrade = await readCard();
  assert.equal(upgrade.update_available, true);
  const stale = await admin.raw(domain + "/install_dashboard_card", {
    device_id: deviceId, card_id: cardId, selection: listed.candidate_key,
  });
  assert.equal(stale.error?.code, "card_selection_changed");
  const rejected = await admin.raw(domain + "/install_dashboard_card", {
    device_id: deviceId, card_id: cardId, selection: upgrade.candidate_key,
  });
  assert.equal(rejected.error?.code, "card_digest_mismatch");
  const retained = await readCard();
  assert.equal(retained.state, "installed");
  assert.equal(retained.installed_tag, firstTag);
  assert.equal(retained.previous_url, installed.previous_url);
  const original = await fetch(ha.origin + retained.previous_url);
  assert.equal(original.status, 200);
  assert.equal(createHash("sha256").update(Buffer.from(await original.arrayBuffer())).digest("hex"), installedDigest);
  await admin.send("dashboard_card_fixture/control", { revision: 2, bad: false });
  await install(upgrade);
  if (mode === "yaml") {
    const pending = await readCard();
    assert.equal(pending.state, "yaml_pending");
    await yamlResources(pending.resource_url);
  }
  const version2 = await readCard();
  assert.equal(version2.installed_tag, nextTag);
  assert.equal(version2.update_available, false);

  await admin.send(domain + "/remove_dashboard_card", { card_id: cardId });
  if (mode === "yaml") {
    assert.equal((await readCard()).state, "yaml_pending");
    await yamlResources(null);
  }
  assert.equal((await readCard()).owned, false);
  assert.equal((await fetch(ha.origin + version2.previous_url)).status, 404);
  await writeFile(join(stage, "acceptance-" + mode + ".json"), JSON.stringify({
    ha: "2026.11.1", mode, digest: installedDigest,
    installed: true, updated: true, rejected_bad_digest: true, denied_non_admin: true, removed: true,
    supported_refresh: mode === "storage",
  }, null, 2));
  console.log(`PASS Dashboard card ${mode}: install, update, rejection, ownership and uninstall`);
} finally {
  admin.close();
}
