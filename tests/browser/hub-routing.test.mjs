import assert from "node:assert/strict";
import test from "node:test";

import { launchBrowser } from "./common/panel.mjs";
import { loadNavigationPanel } from "./common/navigation.mjs";

test("Hub URLs follow list and detail visits and restore them with browser history", async () => {
  const browser = await launchBrowser();
  try {
    const page = await browser.newPage({ viewport: { width: 900, height: 700 } });
    await loadNavigationPanel(page);
    await page.getByRole("button", { name: /Device 0/ }).waitFor();
    assert.equal(new URL(page.url()).pathname, "/sonoff-device-hub");
    assert.equal(new URL(page.url()).search, "");

    await page.getByRole("button", { name: "Supported Devices", exact: true }).click();
    await page.getByRole("heading", { name: "Supported Devices", level: 1 }).waitFor();
    assert.equal(new URL(page.url()).search, "?view=supported");
    await page.getByRole("button", { name: /TEST-NAV/ }).click();
    await page.getByRole("heading", { name: "TEST-NAV", level: 1 }).waitFor();
    assert.equal(new URL(page.url()).search, "?model=test-nav");

    await page.goBack();
    await page.getByRole("heading", { name: "Supported Devices", level: 1 }).waitFor();
    await page.goBack();
    await page.getByRole("heading", { name: "Sonoff Device Hub" }).waitFor();
    await page.goForward();
    await page.getByRole("heading", { name: "Supported Devices", level: 1 }).waitFor();
    await page.goForward();
    await page.getByRole("heading", { name: "TEST-NAV", level: 1 }).waitFor();

    await page.getByRole("button", { name: "Back to Supported Devices" }).click();
    await page.getByRole("heading", { name: "Supported Devices", level: 1 }).waitFor();
    await page.goForward();
    await page.getByRole("heading", { name: "TEST-NAV", level: 1 }).waitFor();
  } finally {
    await browser.close();
  }
});

test("List filters and scroll stay with each history entry", async () => {
  const browser = await launchBrowser();
  try {
    const page = await browser.newPage({ viewport: { width: 700, height: 280 } });
    await loadNavigationPanel(page);
    const search = page.getByRole("searchbox");
    await page.getByRole("button", { name: /Device 0/ }).waitFor();
    await search.fill("Device 0");
    await page.getByRole("button", { name: "Updates 1" }).click();
    await page.locator(".content").evaluate((el) => { el.scrollTop = 40; });
    await page.getByRole("button", { name: /Device 0/ }).click();
    await page.getByRole("heading", { name: "Device 0", level: 1 }).waitFor();
    await page.goBack();
    await page.getByRole("button", { name: /Device 0/ }).waitFor();
    assert.equal(await search.inputValue(), "Device 0");
    await page.getByRole("button", { name: "Updates 1", pressed: true }).waitFor();

    await page.getByRole("button", { name: "Supported Devices", exact: true }).click();
    await page.getByRole("searchbox").fill("NAV");
    await page.getByRole("button", { name: /TEST-NAV/ }).click();
    await page.getByRole("button", { name: "Back to Supported Devices" }).click();
    assert.equal(await page.getByRole("searchbox").inputValue(), "NAV");
    await page.getByRole("button", { name: "Back to My Devices" }).click();
    assert.equal(await search.inputValue(), "Device 0");
  } finally {
    await browser.close();
  }
});

test("More actions opens global pages and returns to the opener", async () => {
  const browser = await launchBrowser();
  try {
    const page = await browser.newPage();
    await loadNavigationPanel(page);
    await page.getByRole("button", { name: "Supported Devices", exact: true }).click();
    await page.getByRole("searchbox").fill("NAV");
    await page.getByRole("button", { name: "More actions" }).click();
    await page.getByRole("menuitem", { name: "Catalog source" }).click();
    await page.getByRole("heading", { name: "Catalog source", level: 1 }).waitFor();
    assert.equal(new URL(page.url()).search, "?view=source");
    await page.getByRole("button", { name: "Back to Supported Devices" }).click();
    await page.getByRole("heading", { name: "Supported Devices", level: 1 }).waitFor();
    assert.equal(await page.getByRole("searchbox").inputValue(), "NAV");

    await page.getByRole("button", { name: "More actions" }).click();
    await page.getByRole("menuitem", { name: "Manage installed cards" }).click();
    await page.getByRole("heading", { name: "Manage installed cards", level: 1 }).waitFor();
    assert.equal(new URL(page.url()).search, "?view=cards");
    await page.goBack();
    await page.getByRole("heading", { name: "Supported Devices", level: 1 }).waitFor();

    await page.getByRole("button", { name: /TEST-NAV/ }).click();
    await page.getByRole("heading", { name: "TEST-NAV", level: 1 }).waitFor();
    await page.getByRole("button", { name: "More actions" }).click();
    await page.getByRole("menuitem", { name: "Manage installed cards" }).click();
    await page.getByRole("heading", { name: "Manage installed cards", level: 1 }).waitFor();
    await page.getByRole("button", { name: "Back to previous page" }).click();
    await page.getByRole("heading", { name: "TEST-NAV", level: 1 }).waitFor();
  } finally {
    await browser.close();
  }
});

test("Direct Hub URLs, invalid targets and a missing device stay inside the panel", async () => {
  const browser = await launchBrowser();
  try {
    const page = await browser.newPage();
    await loadNavigationPanel(page, { path: "/sonoff-device-hub?device=dev0" });
    await page.getByRole("heading", { name: "Device 0", level: 1 }).waitFor();
    await page.getByRole("button", { name: "Back to My Devices" }).click();
    await page.getByRole("heading", { name: "Sonoff Device Hub" }).waitFor();

    await loadNavigationPanel(page, { path: "/sonoff-device-hub?view=nope&keep=1" });
    await page.getByRole("heading", { name: "Sonoff Device Hub" }).waitFor();
    assert.equal(new URL(page.url()).search, "?keep=1");

    await loadNavigationPanel(page, { path: "/sonoff-device-hub?device=missing" });
    await page.getByText("This device is no longer available in Home Assistant.").waitFor();
    assert.equal(new URL(page.url()).search, "");

    await loadNavigationPanel(page, { developer: false, path: "/sonoff-device-hub?view=source" });
    await page.getByRole("heading", { name: "Sonoff Device Hub" }).waitFor();
    assert.equal(await page.getByRole("heading", { name: "Catalog source" }).count(), 0);

    await loadNavigationPanel(page, { path: "/sonoff-device-hub?view=cards" });
    await page.getByRole("heading", { name: "Manage installed cards", level: 1 }).waitFor();
    await page.getByRole("button", { name: "Back to My Devices" }).click();
    await page.getByRole("heading", { name: "Sonoff Device Hub" }).waitFor();
  } finally {
    await browser.close();
  }
});

test("A late detail response cannot replace the page chosen by history", async () => {
  const browser = await launchBrowser();
  try {
    const page = await browser.newPage();
    await loadNavigationPanel(page);
    await page.getByRole("button", { name: "Supported Devices", exact: true }).click();
    await page.evaluate(() => { window.navFixture.delayDetail = true; });
    await page.getByRole("button", { name: /TEST-NAV/ }).click();
    await page.waitForFunction(() => window.navFixture.resumeDetail);
    await page.goBack();
    await page.getByRole("heading", { name: "Supported Devices", level: 1 }).waitFor();
    await page.evaluate(() => {
      window.navFixture.delayDetail = false;
      window.navFixture.resumeDetail();
    });
    await page.getByRole("heading", { name: "Supported Devices", level: 1 }).waitFor();
    assert.equal(await page.getByRole("heading", { name: "TEST-NAV", level: 1 }).count(), 0);
  } finally {
    await browser.close();
  }
});
