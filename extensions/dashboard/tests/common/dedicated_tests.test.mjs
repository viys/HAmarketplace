import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { describe, it } from "node:test";
import { fileURLToPath } from "node:url";
import {
  dedicatedTestNames,
  officialCatalogCards,
  officialModuleFiles,
} from "../../../../tools/dashboard/dedicated_tests.mjs";

const dashboard = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");
const cards = officialCatalogCards(dashboard);

describe("official dashboard inventory", () => {
  for (const card of cards) {
    const modulePath = path.join(dashboard, "sonoff", card.asset);
    const testPath = path.join(dashboard, "tests", `${path.basename(card.asset, ".js")}.test.mjs`);

    it(`finds dashboard module for ${card.id}`, () => {
      if (!fs.existsSync(modulePath)) {
        assert.fail(`missing or invalid local card: ${modulePath}`);
      }
    });

    it(`finds dedicated test for ${card.id}`, () => {
      if (!fs.existsSync(testPath)) {
        assert.fail(`missing dedicated dashboard test: ${testPath}`);
      }
    });
  }

  it("rejects dashboard modules that are not listed in the catalog", () => {
    const expected = new Set(cards.map((card) => card.asset));
    const extra = officialModuleFiles(dashboard).filter((name) => !expected.has(name));
    if (extra.length) {
      assert.fail(`dashboard modules missing from catalog: ${extra.join(", ")}`);
    }
  });

  it("rejects dedicated tests whose dashboard module does not exist", () => {
    const extra = dedicatedTestNames(dashboard).filter((name) => {
      const asset = name.replace(/\.test\.mjs$/, ".js");
      return !fs.existsSync(path.join(dashboard, "sonoff", asset));
    });
    if (extra.length) {
      assert.fail(`missing dashboards for tests: ${extra.join(", ")}`);
    }
  });
});
