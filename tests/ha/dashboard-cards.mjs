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
const cardId = "trv-schedule-card";
const deviceId = "one";
const pass = randomBytes(20).toString("hex");
await ha.waitFor(async () => (await fetch(ha.origin + "/manifest.json")).ok, "HA onboarding");
const user = await ha.http("/api/onboarding/users", { method: "POST", body: {
  name: "Dashboard fixture", username: "fixture-admin", password: pass, client_id: ha.origin + "/", language: "en",
} });
const credentials = await ha.exchange(user.auth_code);
const token = credentials.access_token;
for (const step of ["core_config", "analytics", "integration"]) {
  await ha.http("/api/onboarding/" + step, {
    method: "POST", token, body: { client_id: ha.origin + "/", redirect_uri: ha.origin + "/" },
  });
}
const admin = await ha.socket(token);
await ha.waitFor(async () => (await admin.raw("dashboard_card_fixture/control", { revision: 1, bad: false })).success,
  "fixture transport registration");
const form = await ha.http("/api/config/config_entries/flow", { method: "POST", token, body: { handler: domain } });
const created = await ha.http("/api/config/config_entries/flow/" + form.flow_id, {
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
  await ha.waitFor(async () => (await readCard()).id === cardId, "Dashboard catalog");
  const { items } = await admin.send(domain + "/list_devices");
  assert.deepEqual(items.map((item) => [item.id, item.compatible_count]), [["one", 1], ["two", 1]]);
  const listed = await readCard();
  assert.equal(listed.state, "available");
  assert.equal(listed.candidate_digest, null);
  const install = (sha256) => admin.send(domain + "/install_dashboard_card", {
    device_id: deviceId, card_id: cardId, ...(sha256 ? { sha256 } : {}),
  });

  const ordinary = await admin.send("config/auth/create", { name: "Ordinary", group_ids: ["system-users"] });
  await admin.send("config/auth_provider/homeassistant/create", {
    user_id: ordinary.user.id, username: "ordinary", password: pass,
  });
  const nonAdmin = await ha.socket(await ha.login("ordinary", pass));
  try {
    const denied = await nonAdmin.raw(domain + "/install_dashboard_card", {
      device_id: deviceId, card_id: cardId,
    });
    assert.equal(denied.error?.code, "unauthorized");
  } finally {
    nonAdmin.close();
  }

  // Tip bytes resolve on Install; list no longer prefetches sha256.
  await install();
  let installed = await readCard();
  if (mode === "yaml") {
    assert.equal(installed.state, "yaml_pending");
    await yamlResources(installed.resource_url);
    installed = await readCard();
  }
  assert.equal(installed.state, "installed");
  assert.equal(installed.installed_tag, "v1.0.0");
  assert.deepEqual(await readCard("two"), installed);
  const response = await fetch(ha.origin + installed.previous_url);
  assert.equal(response.status, 200);
  const installedDigest = createHash("sha256").update(Buffer.from(await response.arrayBuffer())).digest("hex");
  await install(installedDigest);
  assert.equal((await admin.send("lovelace/resources")).filter(({ url }) => url === installed.previous_url).length, 1);

  if (mode === "storage") {
    // Avoid HA's Overview home: create a classic Lovelace path that hosts the card.
    const dashboardPath = "fixture-card";
    await admin.send("lovelace/dashboards/create", {
      title: "Fixture Card", url_path: dashboardPath, icon: "mdi:calendar",
      require_admin: false, show_in_sidebar: true,
    });
    await admin.send("lovelace/config/save", {
      url_path: dashboardPath,
      config: { views: [{
        title: "Fixture Dashboard",
        cards: [{ type: "custom:trv-schedule-card", entity: "climate.fixture_valve" }],
      }] },
    });
    const browser = await chromium.launch({ channel: "chrome" });
    try {
      const page = await browser.newPage();
      const errors = [];
      page.on("pageerror", (error) => errors.push(error.message));
      await page.addInitScript(({ origin, credentials }) => {
        localStorage.setItem("hassTokens", JSON.stringify({
          hassUrl: origin, clientId: origin + "/", ...credentials,
          expires: Date.now() + credentials.expires_in * 1000,
        }));
      }, { origin: ha.origin, credentials });
      await page.goto(ha.origin + "/" + dashboardPath);
      const card = page.locator("trv-schedule-card");
      try {
        await page.waitForFunction(() => !!customElements.get("trv-schedule-card"), null, { timeout: 20000 });
        await card.locator('button[data-action="step"][data-d="0.5"]').first().click({ timeout: 15000 });
      } catch (error) {
        const details = await page.evaluate(() => {
          const host = document.querySelector("home-assistant");
          return {
            path: location.pathname, title: document.title, auth: !!host?.hass?.user,
            moduleLoaded: !!customElements.get("trv-schedule-card"),
            text: document.body.innerText.slice(0, 600),
          };
        });
        await writeFile(join(stage, "browser-failure.json"), JSON.stringify({ ...details, errors }, null, 2));
        await page.screenshot({ path: join(stage, "browser-failure.png") });
        throw error;
      }
      await card.locator('button[data-action="save"]').click();
      await ha.waitFor(async () => {
        const state = await ha.http("/api/states/text.fixture_valve_weekly_schedule_monday", { token });
        return state.state.startsWith("00:00/16.5");
      }, "simulated schedule saved from HA Dashboard");
    } finally {
      await browser.close();
    }
  }

  await admin.send("dashboard_card_fixture/control", { revision: 2, bad: true });
  await admin.send(domain + "/refresh_catalog");
  const rejected = await admin.raw(domain + "/install_dashboard_card", {
    device_id: deviceId, card_id: cardId,
  });
  assert.ok(rejected.error?.code);
  assert.equal((await readCard()).installed_tag, "v1.0.0");
  await admin.send("dashboard_card_fixture/control", { revision: 2, bad: false });
  await install();
  if (mode === "yaml") {
    const pending = await readCard();
    assert.equal(pending.state, "yaml_pending");
    await yamlResources(pending.resource_url);
  }
  const version2 = await readCard();
  assert.equal(version2.installed_tag, "fixture-v2");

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
    simulated_dashboard_save: mode === "storage",
  }, null, 2));
  console.log(`PASS Dashboard card ${mode}: install, update, rejection, ownership and uninstall`);
} finally {
  admin.close();
}
