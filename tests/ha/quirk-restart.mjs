import assert from "node:assert/strict";
import { randomBytes } from "node:crypto";
import { fileURLToPath } from "node:url";

import { chromium } from "../../frontend/node_modules/playwright/index.mjs";
import { isolatedHA } from "./isolated-ha.mjs";

const [name] = process.argv.slice(2);
assert.match(name, /^sonoff-hub-c3-[0-9a-f]{12}$/);
const scope = { extension_id: "fixture-c3" };
const { origin, docker, http, socket, exchange, login, waitFor } = isolatedHA(name, "p0-c3", 18130);
const base = origin + "/";
const hub = (suffix) => "sonoff_device_hub/" + suffix;
const username = "c3-fixture-admin";
const password = randomBytes(24).toString("hex");
const evidence = fileURLToPath(new URL("../../build/p0-c3/ha-hub-quirk-review.png", import.meta.url));

/** Wait for the test container's HTTP service after a boot. */
async function ready() {
  await waitFor(async () => (await fetch(base + "manifest.json", {
    signal: AbortSignal.timeout(1500),
  })).ok, "restarted HA", 180);
}

await ready();
const created = await http("/api/onboarding/users", { method: "POST", body: {
  name: "C3 Fixture Admin", username, password,
  language: "en", client_id: base,
} });
const token = (await exchange(created.auth_code)).access_token;
for (const step of ["core_config", "analytics", "integration"]) {
  await http("/api/onboarding/" + step, { method: "POST", token, body: { client_id: base, redirect_uri: base } });
}
let admin = await socket(token);
let browser;
let otherAdmin;

/** Create and authenticate only a disposable account belonging to this fixture. */
async function account(user, group) {
  const createdUser = await admin.send("config/auth/create", { name: user, group_ids: [group] });
  await admin.send("config/auth_provider/homeassistant/create", { user_id: createdUser.user.id, username: user, password });
  return socket(await login(user, password));
}

/** Check the journal immediately after approval and after a new HA process loads it. */
async function checkInstalled(version) {
  const { quirk } = await admin.send(hub("get_quirk"), scope);
  assert.equal(quirk.state, "idle");
  assert.equal(quirk.zha_configured, true);
  assert.equal(quirk.operation_id, null);
  assert.equal(quirk.installed_version, version);
  assert.equal(quirk.restart_required, undefined);
}

/** Restart only this fixture and inspect native cluster resolution in the new process. */
async function reboot(previous, version, clusters) {
  admin.close();
  docker("restart", name);
  await ready();
  admin = await socket(token);
  let observed;
  await waitFor(async () => {
    observed = await admin.send("quirk_restart_fixture/status");
    return observed.boot !== previous;
  }, "new C3 boot", 120);
  assert.deepEqual(observed.clusters, clusters);
  await waitFor(() => admin.send(hub("get_status")), "restarted Hub entry");
  await admin.send(hub("refresh_catalog"));
  await checkInstalled(version);
}

/** Verify that the file changes immediately but the native device changes only on restart. */
async function change(action, version, previousClusters, nextClusters) {
  const plan = await admin.send(hub("prepare_quirk"), { ...scope, action });
  const approval = await admin.send(hub("approve_quirk"), { ...scope, plan_id: plan.plan_id });
  assert.equal(approval.restart_required, true);
  await checkInstalled(version);
  const before = await admin.send("quirk_restart_fixture/status");
  assert.deepEqual(before.clusters, previousClusters);
  await reboot(before.boot, version, nextClusters);
}

try {
  await waitFor(() => admin.send("quirk_restart_fixture/status"), "C3 fixture initialization");
  const entry = await http("/api/config/config_entries/flow", { method: "POST", token, body: { handler: "sonoff_device_hub" } });
  const createdEntry = entry.type === "form"
    ? await http("/api/config/config_entries/flow/" + entry.flow_id, { method: "POST", token, body: {} })
    : entry;
  assert.equal(createdEntry.type, "create_entry");
  await waitFor(async () => (await admin.send(hub("get_quirk"), scope)).quirk?.available_version === "1.0.0",
    "isolated model catalog");
  assert.deepEqual(await admin.send(hub("get_quirk")), { quirk: null });
  assert.equal((await admin.raw(hub("prepare_quirk"), { action: "install" })).error.code, "quirk_unavailable");
  assert.equal((await admin.raw(hub("prepare_quirk"), { action: "install", device_id: "another-device" })).error.code,
    "quirk_unavailable");

  const user = await account("c3-fixture-user", "system-users");
  try {
    for (const [suffix, fields] of [
      ["get_quirk", {}], ["prepare_quirk", { action: "install" }], ["approve_quirk", { plan_id: "1".repeat(32) }],
      ["verify_quirk", { operation_id: "1".repeat(32) }], ["rollback_quirk", { operation_id: "1".repeat(32) }],
    ]) assert.equal((await user.raw(hub(suffix), fields)).error.code, "unauthorized");
  } finally {
    user.close();
  }
  otherAdmin = await account("c3-fixture-reviewer", "system-admin");
  const ownerPlan = await admin.send(hub("prepare_quirk"), { ...scope, action: "install" });
  assert.equal((await otherAdmin.raw(hub("approve_quirk"), { ...scope, plan_id: ownerPlan.plan_id })).error.code, "invalid_plan");

  browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 760, height: 950 } });
  page.setDefaultTimeout(25000);
  await page.goto(origin + "/sonoff-device-hub");
  await page.locator('input[name="username"]').fill(username);
  await page.locator('input[name="password"]').fill(password);
  await page.locator('input[name="password"]').press("Enter");
  await page.getByRole("button", { name: "Supported Devices", exact: true }).click();
  await page.getByRole("button", { name: /HUB-C3-RESTART-FIXTURE/ }).click();
  const install = page.getByRole("button", { name: "Install", exact: true });
  await install.waitFor();
  await checkInstalled(null);
  await page.screenshot({ path: evidence });
  // Dismiss the first confirmation and ensure no module has been installed.
  for (const approve of [false, true]) {
    const dialogEvent = page.waitForEvent("dialog");
    const clicked = install.click();
    const dialog = await dialogEvent;
    assert.match(dialog.message(), /Install the ZHA Quirk for HUB-C3-RESTART-FIXTURE 1\.0\.0/);
    if (approve) await dialog.accept();
    else {
      await dialog.dismiss();
      await checkInstalled(null);
    }
    await clicked;
  }
  const reminder = page.getByText("Restart Home Assistant to apply the changes.", { exact: true });
  await reminder.waitFor();
  await page.getByRole("button", { name: "More actions" }).click();
  await page.getByRole("menuitem", { name: "Refresh catalog" }).click();
  await page.getByText("Refreshing catalog…").waitFor({ state: "hidden" });
  await page.getByRole("button", { name: "Uninstall", exact: true }).waitFor();
  assert.equal((await page.locator(".notice").innerText()).trim(), "");
  assert.ok(await reminder.isVisible());
  await checkInstalled("1.0.0");
  const firstBoot = await admin.send("quirk_restart_fixture/status");
  assert.deepEqual(firstBoot.clusters, [0]);
  await browser.close();
  browser = undefined;
  otherAdmin.close();
  otherAdmin = undefined;
  console.log("PASS native admin authorization, owner isolation, cancellation and explicit approval");

  await reboot(firstBoot.boot, "1.0.0", [0, 0xfc11]);
  assert.equal((await admin.send(hub("get_quirk"), scope)).quirk.update_available, true);
  console.log("PASS install loads the native ZHA cluster after restart and detects the newer catalog version");
  await change("update", "2.0.0", [0, 0xfc11], [0, 0xfc12]);
  assert.equal((await admin.send(hub("get_quirk"), scope)).quirk.update_available, false);
  console.log("PASS update loads the new cluster and clears the update flag");
  await change("remove", null, [0, 0xfc12], [0]);
  console.log("PASS uninstall restores the raw topology after restart");
} finally {
  admin.close();
  otherAdmin?.close();
  await browser?.close();
}
// Flush evidence before releasing the disposable container if native sockets close slowly.
await new Promise((resolve) => process.stdout.write("", resolve));
process.exit(0);
