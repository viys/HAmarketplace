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
      await panel.getByRole("button", { name: "Supported Devices", exact: true }).click();
      const search = panel.getByRole("searchbox");
      await search.fill("panel");
      await panel.getByRole("button", { name: /TEST-PANEL/ }).click();
      await panel.getByRole("button", { name: "Uninstall", exact: true }).waitFor();
      await admin.send("dashboard_card_fixture/control", { revision: 2, bad: true });
      await panel.getByRole("button", { name: "More actions" }).click();
      await panel.getByRole("menuitem", { name: "Refresh catalog" }).click();
      await panel.getByRole("button", { name: "Update", exact: true }).waitFor();
      await panel.getByRole("button", { name: "Back to Supported" }).click();
      assert.equal(await search.inputValue(), "panel");
      assert.equal(await panel.locator(".supported-tools .summary").innerText(), "1 product · 1 update available");
    } finally {
      await browser.close();
    }
  } else {
    await admin.send("dashboard_card_fixture/control", { revision: 2, bad: true });
    await admin.send(domain + "/refresh_catalog");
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
