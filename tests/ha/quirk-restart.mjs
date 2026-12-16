import assert from "node:assert/strict";
import { randomBytes } from "node:crypto";
import { fileURLToPath } from "node:url";

import { chromium } from "../../frontend/node_modules/playwright/index.mjs";
import { isolatedHA } from "./isolated-ha.mjs";

const name = "sonoff-hub-c3-restart-20261203";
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

/** Restart only the verified fixture and prove it has a new boot and the same journal. */
async function reboot(previous, operation, expected, clusters) {
  admin.close();
  docker("restart", name);
  await ready();
  admin = await socket(token);
  let observed;
  await waitFor(async () => {
    observed = await admin.send("quirk_restart_fixture/status");
    return observed.boot !== previous;
  }, "new C3 boot");
  assert.deepEqual(observed.clusters, clusters);
  await waitFor(() => admin.send(hub("get_status")), "restarted Hub entry");
  assert.deepEqual(await admin.send(hub("get_quirk")), { quirk: null });
  await admin.send("quirk_restart_fixture/select", { revision: 2 });
  const mounted = (await admin.send(hub("get_quirk"))).quirk;
  assert.equal(mounted.operation_id, operation);
  assert.equal(mounted.state, expected);
}

/** Stage an operation and prove it stays pending while HA still uses the old state. */
async function stage(change, expectedClusters) {
  const before = await admin.send("quirk_restart_fixture/status");
  assert.deepEqual(before.clusters, expectedClusters);
  const plan = await admin.send(hub("prepare_quirk"), { action: change });
  const { quirk } = await admin.send(hub("approve_quirk"), { plan_id: plan.plan_id });
  assert.equal(quirk.state, "restart_required");
  const early = await admin.raw(hub("verify_quirk"), { operation_id: quirk.operation_id });
  assert.equal(early.error.code, "verification_pending");
  return { boot: before.boot, operation: quirk.operation_id };
}

try {
  await waitFor(() => admin.send("quirk_restart_fixture/status"), "C3 fixture initialization");
  const entry = await http("/api/config/config_entries/flow", { method: "POST", token, body: { handler: "sonoff_device_hub" } });
  assert.equal(entry.type, "create_entry");
  assert.deepEqual(await admin.send(hub("get_quirk")), { quirk: null });
  assert.equal((await admin.raw(hub("prepare_quirk"), { action: "install" })).error.code, "quirk_unavailable");
  await admin.send("quirk_restart_fixture/select", { revision: 1 });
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
  const ownerPlan = await admin.send(hub("prepare_quirk"), { action: "install" });
  assert.equal((await otherAdmin.raw(hub("approve_quirk"), { plan_id: ownerPlan.plan_id })).error.code, "invalid_plan");

  browser = await chromium.launch({ channel: "chrome" });
  const page = await browser.newPage({ viewport: { width: 760, height: 950 } });
  page.setDefaultTimeout(25000);
  await page.goto(origin + "/sonoff-device-hub");
  await page.locator('input[name="username"]').fill(username);
  await page.locator('input[name="password"]').fill(password);
  await page.locator('input[name="password"]').press("Enter");
  await page.getByRole("button", { name: "ZHA Quirks", exact: true }).click();
  await page.getByRole("button", { name: "Install Quirk", exact: true }).click();
  await page.getByRole("heading", { name: "Review Quirk change" }).waitFor();
  await page.getByText("HUB-C3-RESTART-FIXTURE · fixture-c3", { exact: true }).waitFor();
  assert.equal((await admin.send(hub("get_quirk"))).quirk.state, "idle");
  await page.screenshot({ path: evidence });
  await page.getByRole("button", { name: "Confirm changes", exact: true }).click();
  await page.getByRole("button", { name: "Verify after restart", exact: true }).click();
  await page.getByText("ZHA has not applied the expected Quirk state yet.").waitFor();
  const otherStatus = (await otherAdmin.send(hub("get_quirk"))).quirk;
  assert.equal(otherStatus.state, "busy");
  assert.equal(otherStatus.operation_id, null);
  const initial = (await admin.send(hub("get_quirk"))).quirk;
  assert.equal((await otherAdmin.raw(hub("rollback_quirk"), { operation_id: initial.operation_id })).error.code, "invalid_operation");
  const firstBoot = await admin.send("quirk_restart_fixture/status");
  let staged = { boot: firstBoot.boot, operation: initial.operation_id };
  await browser.close();
  browser = undefined;
  otherAdmin.close();
  otherAdmin = undefined;
  console.log("PASS real Hub browser review, explicit approval, native admin authorization and owner isolation");

  await reboot(staged.boot, staged.operation, "restart_required", [0, 0xfc11]);
  assert.equal((await admin.send(hub("verify_quirk"), { operation_id: staged.operation })).quirk.installed_version, "1".repeat(40));
  console.log("PASS install stays pending until restart, then verifies the actual ZHA-added cluster");

  staged = await stage("update", [0, 0xfc11]);
  await reboot(staged.boot, staged.operation, "restart_required", [0, 0xfc12]);
  const v2 = await admin.send("quirk_restart_fixture/status");
  assert.equal((await admin.send(hub("rollback_quirk"), { operation_id: staged.operation })).quirk.state, "rollback_restart_required");
  await reboot(v2.boot, staged.operation, "rollback_restart_required", [0, 0xfc11]);
  assert.equal((await admin.send(hub("verify_quirk"), { operation_id: staged.operation })).quirk.installed_version, "1".repeat(40));
  console.log("PASS update loads the new cluster; rollback restores the old revision across another restart");

  staged = await stage("update", [0, 0xfc11]);
  await reboot(staged.boot, staged.operation, "restart_required", [0, 0xfc12]);
  assert.equal((await admin.send(hub("verify_quirk"), { operation_id: staged.operation })).quirk.installed_version, "2".repeat(40));
  staged = await stage("remove", [0, 0xfc12]);
  await reboot(staged.boot, staged.operation, "restart_required", [0]);
  const final = (await admin.send(hub("verify_quirk"), { operation_id: staged.operation })).quirk;
  assert.equal(final.installed_version, null);
  assert.equal(final.state, "idle");
  console.log("PASS confirmed update and removal survive HA restarts and return the device to its raw topology");
} finally {
  admin.close();
  otherAdmin?.close();
  await browser?.close();
}
// Flush evidence before releasing the disposable container if native sockets close slowly.
await new Promise((resolve) => process.stdout.write("", resolve));
process.exit(0);
