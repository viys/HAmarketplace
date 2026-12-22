/** Require catalog cards, dashboard modules, and dedicated Node tests to match. */
import fs from "node:fs";
import path from "node:path";

const CARD_ID = /^[a-z0-9]+(?:-[a-z0-9]+)*$/;
const CARD_ASSET = /^[a-z0-9][a-z0-9._-]{0,95}\.js$/;

function walkFiles(directory, predicate, files = []) {
  if (!fs.existsSync(directory)) return files;
  for (const entry of fs.readdirSync(directory, { withFileTypes: true })) {
    const full = path.join(directory, entry.name);
    if (entry.isDirectory()) walkFiles(full, predicate, files);
    else if (predicate(full, entry.name)) files.push(full);
  }
  return files;
}

function unquote(value) {
  return value.replace(/^['"]|['"]$/g, "");
}

export function officialCatalogCards(dashboard) {
  const catalog = path.join(dashboard, "catalog.yaml");
  if (!fs.existsSync(catalog)) throw new Error("dashboard catalog is missing");
  const cards = [];
  let group = null;
  let current = null;
  for (const raw of fs.readFileSync(catalog, "utf8").split(/\r?\n/)) {
    const line = raw.replace(/#.*$/, "");
    if (!line.trim()) continue;
    const top = /^(sonoff|upstream):\s*$/.exec(line);
    if (top) {
      group = top[1];
      current = null;
      continue;
    }
    if (group !== "sonoff") continue;
    const id = /^ {2}([^\s:]+):\s*$/.exec(line);
    if (id) {
      if (!CARD_ID.test(id[1])) throw new Error(`invalid dashboard file identity: ${id[1]}`);
      current = { id: id[1], asset: `${id[1]}.js` };
      cards.push(current);
      continue;
    }
    const asset = /^ {4}asset:\s*(\S+)\s*$/.exec(line);
    if (asset && current) {
      current.asset = unquote(asset[1]);
      if (!CARD_ASSET.test(current.asset)) throw new Error(`invalid dashboard file identity: ${current.id}`);
    }
  }
  if (!cards.length) throw new Error("no official dashboard catalog entries found");
  const ids = new Set(cards.map((card) => card.id));
  const assets = new Set(cards.map((card) => card.asset));
  if (ids.size !== cards.length || assets.size !== cards.length) {
    throw new Error("official dashboard catalog ids and assets must be unique");
  }
  return cards;
}

export function officialModuleFiles(dashboard) {
  return walkFiles(path.join(dashboard, "sonoff"), (_file, name) => name.endsWith(".js"))
    .map((file) => path.basename(file))
    .sort();
}

export function officialCardStems(dashboard) {
  return officialCatalogCards(dashboard).map((card) => path.basename(card.asset, ".js")).sort();
}

export function dedicatedTestNames(dashboard) {
  const tests = path.join(dashboard, "tests");
  if (!fs.existsSync(tests)) return [];
  return fs.readdirSync(tests, { withFileTypes: true })
    .filter((entry) => entry.isFile() && entry.name.endsWith(".test.mjs"))
    .map((entry) => entry.name)
    .sort();
}

export function listDashboardTests(dashboard) {
  return walkFiles(path.join(dashboard, "tests"), (_file, name) => name.endsWith(".test.mjs")).sort();
}

export function dedicatedTestProblems(dashboard) {
  const cards = officialCatalogCards(dashboard);
  const modules = officialModuleFiles(dashboard);
  const expectedModules = cards.map((card) => card.asset).sort();
  const expectedTests = cards.map((card) => `${path.basename(card.asset, ".js")}.test.mjs`).sort();
  const actualTests = dedicatedTestNames(dashboard);
  const missingModules = cards
    .filter((card) => !fs.existsSync(path.join(dashboard, "sonoff", card.asset)))
    .map((card) => `${card.id} -> sonoff/${card.asset}`);
  const extraModules = modules.filter((name) => !expectedModules.includes(name));
  const missingTests = expectedTests.filter((name) => !actualTests.includes(name));
  const extraTests = actualTests.filter((name) => !expectedTests.includes(name));
  const missingDashboardsForTests = actualTests
    .map((name) => name.replace(/\.test\.mjs$/, ".js"))
    .filter((asset) => !fs.existsSync(path.join(dashboard, "sonoff", asset)))
    .map((asset) => `sonoff/${asset}`);
  return {
    expectedModules,
    expectedTests,
    actualTests,
    missingModules,
    extraModules,
    missingTests,
    extraTests,
    missingDashboardsForTests,
  };
}

export function assertDedicatedTests(dashboard) {
  const problems = dedicatedTestProblems(dashboard);
  const details = [];
  if (problems.missingModules.length) {
    details.push(`missing dashboard modules: ${problems.missingModules.join(", ")}`);
  }
  if (problems.extraModules.length) {
    details.push(`dashboard modules missing from catalog: ${problems.extraModules.join(", ")}`);
  }
  if (problems.missingDashboardsForTests.length) {
    details.push(`missing dashboards for tests: ${problems.missingDashboardsForTests.join(", ")}`);
  }
  if (problems.missingTests.length) {
    details.push(`missing dedicated dashboard tests: ${problems.missingTests.join(", ")}`);
  }
  if (problems.extraTests.length) {
    details.push(`extra dedicated dashboard tests: ${problems.extraTests.join(", ")}`);
  }
  if (details.length) throw new Error(details.join("; "));
}
