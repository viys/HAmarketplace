import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import test from "node:test";

import { countLabel, labelsFor } from "../../frontend/src/strings.ts";
import { launchBrowser, panelPath } from "./common/panel.mjs";

test("panel translations match config flow locales and preserve runtime tokens", () => {
  // Compare each shipped language against the English interpolation contract.
  const directory = new URL("../../custom_components/sonoff_device_hub/translations/", import.meta.url);
  const panel = new URL("../../frontend/src/locales/", import.meta.url);
  const files = readdirSync(directory).filter(name => name.endsWith(".json")).sort();
  assert.deepEqual(readdirSync(panel).filter(name => name.endsWith(".json")).sort(), files);
  const english = labelsFor("en");
  const token = /\{[^}]+\}|configuration\.yaml|custom_quirks_path|\bzha\b|lovelace\.resources|\/local\/|\bwww\b/g;
  for (const file of files) {
    const labels = labelsFor(file.slice(0, -5));
    assert.deepEqual(labels, JSON.parse(readFileSync(new URL(file, panel), "utf8")), file);
    if (file !== "en.json") assert.notEqual(labels, english, file);
    assert.deepEqual(Object.keys(labels).sort(), Object.keys(english).sort(), file);
    for (const [key, value] of Object.entries(labels)) {
      const expected = english[key];
      if (typeof expected === "string") {
        assert.ok(value.trim(), `${file} ${key}`);
        assert.deepEqual(value.match(token)?.sort(), expected.match(token)?.sort(), `${file} ${key}`);
      } else {
        // All integer count forms must place the number exactly once.
        const few = ["pl.json", "cs.json", "ru.json"].includes(file);
        assert.deepEqual(Object.keys(value).sort(), few ? ["few", "one", "other"] : ["one", "other"]);
        for (const form of Object.values(value)) assert.deepEqual(form.match(token), ["{count}"], `${file} ${key}`);
      }
    }
  }
});

test("model counts follow each language's integer plural rules", () => {
  // Teens and compound numbers distinguish Czech, Polish and Russian.
  for (const [locale, forms] of [
    ["cs", ["modelů", "model", "modely", "modelů", "modelů", "modelů", "modelů"]],
    ["pl", ["modeli", "model", "modele", "modeli", "modeli", "modeli", "modele"]],
    ["ru", ["моделей", "модель", "модели", "моделей", "моделей", "модель", "модели"]],
  ]) {
    for (const [i, count] of [0, 1, 2, 5, 12, 21, 22].entries()) {
      assert.equal(countLabel(labelsFor(locale), "supportedSummary", count), `${count} ${forms[i]}`);
    }
  }
  assert.equal(labelsFor("pt-PT"), labelsFor("en"));
  assert.equal(labelsFor("zh-Hans-HK"), labelsFor("zh-Hans"));
  assert.equal(labelsFor("zh_TW"), labelsFor("zh-Hant"));
});

test("panel labels follow the HA user language", async () => {
  const browser = await launchBrowser();
  try {
    const page = await browser.newPage();
    await page.setContent("<sonoff-device-hub></sonoff-device-hub>");
    await page.addScriptTag({ path: panelPath, type: "module" });
    // Render both counts on the same panel while switching HA languages.
    const show = (language) => page.evaluate((uiLanguage) => {
      const connection = Object.assign(new EventTarget(), { connected: true });
      document.querySelector("sonoff-device-hub").hass = {
        language: uiLanguage,
        connection,
        callWS: async (message) => {
          if (message.type === "sonoff_device_hub/compare_extension_updates") return { compared: true, update_revision: 0 };

          const items = message.type.endsWith("/get_overview") ? [1, 2].map(count => ({
            id: String(count), name: `Sensor ${count}`, model: "TEST-SENSOR", integration: "zha",
            discovery_token: String(count).repeat(64),
            state: "compatible", compatible_count: count, reasons: ["supported"],
            new_extensions: Array.from({ length: count }, (_, i) => ({ type: "blueprint", id: `sample-${i}` })),
          })) : [];
          return { catalog: { freshness: "fresh", outcome: "updated", last_checked_at: "2026-01-01T00:00:00Z", generated_at: null, safe_error: null, }, update_revision: 0, items, next_cursor: null, inventory_revision: "fixture", catalog_revision: 1 };
        },
      };
    }, language);

    await page.setViewportSize({ width: 320, height: 800 });
    for (const [locale, heading, single, plural] of [
      ["en", "My Devices", "1 new", "2 new"],
      ["de-DE", "Meine Geräte", "1 neu", "2 neu"],
      ["it", "I miei dispositivi", "1 novità", "2 novità"],
      ["fr", "Mes appareils", "1 nouvelle", "2 nouvelles"],
      ["es-ES", "Mis dispositivos", "1 nueva", "2 nuevas"],
      ["pt_BR", "Meus dispositivos", "1 nova", "2 novas"],
      ["cs", "Moje zařízení", "1 nové", "2 nová"],
      ["id", "Perangkat saya", "1 baru", "2 baru"],
      ["ja-JP", "マイデバイス", "新着1件", "新着2件"],
      ["ko", "내 기기", "신규 1개", "신규 2개"],
      ["nl", "Mijn apparaten", "1 nieuw", "2 nieuw"],
      ["pl", "Moje urządzenia", "1 nowe", "2 nowe"],
      ["ru", "Мои устройства", "1 новое", "2 новых"],
      ["th", "อุปกรณ์ของฉัน", "ใหม่ 1 รายการ", "ใหม่ 2 รายการ"],
      ["tr", "Cihazlarım", "1 yeni", "2 yeni"],
      ["vi", "Thiết bị của tôi", "1 mới", "2 mới"],
      ["zh-Hant", "我的裝置", "1 項新增", "2 項新增"],
      ["zh-Hans", "我的设备", "1 项新增", "2 项新增"],
    ]) {
      await show(locale);
      await page.getByRole("heading", { name: heading, exact: true }).waitFor();
      await page.locator(".new-count").nth(1).waitFor();
      assert.deepEqual(await page.locator(".new-count").allInnerTexts(), [single, plural]);
      assert.equal(await page.locator(".content").evaluate(el => el.scrollWidth > el.clientWidth), false, locale);
    }
    await page.getByRole("heading", { name: "我的设备", exact: true }).waitFor();
    await page.getByRole("button", { name: "支持的设备", exact: true }).waitFor();
    await show("zh-CN");
    await page.getByRole("heading", { name: "我的设备", exact: true }).waitFor();
    await show("zh");
    await page.getByRole("heading", { name: "我的裝置", exact: true }).waitFor();
    await show("en");
    await page.getByRole("heading", { name: "My Devices", exact: true }).waitFor();
  } finally {
    await browser.close();
  }
});
