import { fileURLToPath } from "node:url";

import { chromium } from "../../../frontend/node_modules/playwright/index.mjs";

export const panelPath = fileURLToPath(
  new URL("../../../custom_components/sonoff_device_hub/frontend/panel.js", import.meta.url),
);

export function launchBrowser() {
  return chromium.launch({
    args: process.env.CI ? ["--no-sandbox", "--disable-dev-shm-usage"] : [],
  });
}

/** Reload Hub data through the HA connection, matching a reconnect. */
export async function reloadHub(page) {
  await page.evaluate(() => {
    const connection = document.querySelector("sonoff-device-hub").hass.connection;
    connection.connected = false;
    connection.dispatchEvent(new Event("disconnected"));
    connection.connected = true;
    connection.dispatchEvent(new Event("ready"));
  });
}
