#!/usr/bin/env node
/** Run dashboard tests with c8 and gate overall/changed line and branch coverage. */
import { spawnSync } from "node:child_process";
import { createRequire } from "node:module";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { listDashboardTests } from "./dedicated_tests.mjs";

const require = createRequire(import.meta.url);
const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");
const dashboard = path.join(root, "extensions/dashboard");
const reportDir = path.join(root, "dashboard-coverage-report");
const thresholdsPath = path.join(root, "config/testing/dashboard_coverage_thresholds.json");
const c8Bin = require.resolve("c8/bin/c8.js", { paths: [dashboard] });
const testReporter = pathToFileURL(path.join(root, "tools/dashboard/unittest_reporter.mjs")).href;

function run(command, args, options = {}) {
  const result = spawnSync(command, args, {
    stdio: "inherit",
    cwd: options.cwd || root,
    env: options.env || process.env,
    shell: false,
  });
  if (result.status) process.exit(result.status ?? 1);
}

function loadThresholds() {
  const values = JSON.parse(fs.readFileSync(thresholdsPath, "utf8"));
  const expected = ["changed_lines", "changed_branches", "overall_lines", "overall_branches"];
  if (!values || typeof values !== "object"
      || Object.keys(values).sort().join() !== expected.slice().sort().join()) {
    throw new Error("Thresholds must specify changed/overall lines and branches");
  }
  for (const [name, value] of Object.entries(values)) {
    if (typeof value !== "number" || !Number.isFinite(value) || value < 0 || value > 100) {
      throw new Error(`Invalid percentage threshold for ${name}: ${value}`);
    }
  }
  return values;
}

function changedLines(base) {
  const verify = spawnSync("git", ["rev-parse", "--verify", `${base}^{commit}`], {
    cwd: root,
    encoding: "utf8",
  });
  if (verify.status) throw new Error(verify.stderr || `invalid base: ${base}`);
  const diff = spawnSync(
    "git",
    ["diff", "--no-ext-diff", "--unified=0", base, "--", "extensions/dashboard/sonoff"],
    { cwd: root, encoding: "utf8", maxBuffer: 20 * 1024 * 1024 },
  );
  if (diff.status) throw new Error(diff.stderr || "git diff failed");
  const changed = new Map();
  let file = null;
  for (const line of diff.stdout.split(/\r?\n/)) {
    if (line.startsWith("+++ ")) {
      file = line.startsWith("+++ b/") ? line.slice(6) : null;
      continue;
    }
    if (!file) continue;
    const match = /^@@ .* \+(\d+)(?:,(\d+))? @@/.exec(line);
    if (!match) continue;
    const first = Number(match[1]);
    const count = Number(match[2] || 1);
    const set = changed.get(file) || new Set();
    for (let lineNo = Math.max(1, first); lineNo < first + Math.max(1, count); lineNo += 1) {
      set.add(lineNo);
    }
    changed.set(file, set);
  }
  return changed;
}

function rate(covered, total) {
  return total ? `${covered}/${total} (${((covered / total) * 100).toFixed(1)}%)` : "N/A";
}

function normalize(filePath) {
  return filePath.replaceAll("\\", "/");
}

function evaluate(map, thresholds, changed, hasBase, totals) {
  const overallLines = totals.lines.total;
  const overallLinesHit = totals.lines.covered;
  const overallBranches = totals.branches.total;
  const overallBranchesHit = totals.branches.covered;

  let changedLinesTotal = 0;
  let changedLinesHit = 0;
  let changedBranchesTotal = 0;
  let changedBranchesHit = 0;
  if (hasBase) {
    for (const [relative, lines] of changed.entries()) {
      const key = Object.keys(map).find((item) => normalize(item).endsWith(normalize(relative)));
      const detail = key ? map[key] : null;
      if (!detail) continue;
      for (const lineNo of lines) {
        const hit = detail.l?.[String(lineNo)];
        if (hit === undefined) continue;
        changedLinesTotal += 1;
        if (hit > 0) changedLinesHit += 1;
      }
      if (!detail.branchMap || !detail.b) continue;
      for (const [id, meta] of Object.entries(detail.branchMap)) {
        const start = meta.loc?.start?.line;
        if (!start || !lines.has(start)) continue;
        for (const count of detail.b[id] || []) {
          changedBranchesTotal += 1;
          if (count > 0) changedBranchesHit += 1;
        }
      }
    }
  }

  return [
    { name: "overall_lines", covered: overallLinesHit, total: overallLines, minimum: thresholds.overall_lines },
    { name: "overall_branches", covered: overallBranchesHit, total: overallBranches, minimum: thresholds.overall_branches },
    { name: "changed_lines", covered: changedLinesHit, total: hasBase ? changedLinesTotal : 0, minimum: thresholds.changed_lines },
    { name: "changed_branches", covered: changedBranchesHit, total: hasBase ? changedBranchesTotal : 0, minimum: thresholds.changed_branches },
  ].map((gate) => ({
    ...gate,
    percentage: gate.total ? (gate.covered * 100) / gate.total : null,
    passed: !gate.total || gate.covered * 100 >= gate.total * gate.minimum,
  }));
}

const args = process.argv.slice(2);
let base;
for (let index = 0; index < args.length; index += 1) {
  if (args[index] === "--base") base = args[++index];
}

const thresholds = loadThresholds();
fs.rmSync(reportDir, { recursive: true, force: true });
fs.mkdirSync(reportDir, { recursive: true });

if (!fs.existsSync(path.join(dashboard, "node_modules", "c8"))) {
  run(process.platform === "win32" ? "npm.cmd" : "npm", ["ci"], { cwd: dashboard });
}

const testFiles = listDashboardTests(dashboard);
if (!testFiles.length) {
  throw new Error("no dashboard test files found");
}

run(process.execPath, [
  c8Bin,
  "--all",
  "--reporter=json-summary",
  "--reporter=json",
  "--reporter=text",
  `--reports-dir=${reportDir}`,
  "--include=extensions/dashboard/sonoff/**/*.js",
  "--exclude=extensions/dashboard/tests/**",
  process.execPath,
  "--test",
  `--test-reporter=${testReporter}`,
  ...testFiles,
], { cwd: root });

const summary = JSON.parse(fs.readFileSync(path.join(reportDir, "coverage-summary.json"), "utf8"));
const detailed = JSON.parse(fs.readFileSync(path.join(reportDir, "coverage-final.json"), "utf8"));
const changed = base ? changedLines(base) : new Map();
const total = summary.total;
const gates = evaluate(detailed, thresholds, changed, Boolean(base), total);
const payload = {
  measurement: "dashboard-js",
  notice: "Dashboard JS coverage for first-party sonoff modules. Custom-element UI blocks are ignored by c8.",
  tests_passed: true,
  coverage_passed: gates.every((gate) => gate.passed),
  gates,
  base: base || null,
  changed_files: [...changed.keys()].sort(),
  totals: total,
};
fs.writeFileSync(path.join(reportDir, "coverage.json"), `${JSON.stringify(payload, null, 2)}\n`);

const lines = [
  "# Dashboard JS coverage",
  "",
  payload.notice,
  "",
  `Overall lines: **${rate(total.lines.covered, total.lines.total)}**; branches: **${rate(total.branches.covered, total.branches.total)}**.`,
  "",
  "## Coverage gates",
  "",
  "| Gate | Coverage | Minimum | Result |",
  "| --- | --- | --- | --- |",
];
for (const gate of gates) {
  const actual = gate.total ? `${gate.covered}/${gate.total} (${gate.percentage.toFixed(1)}%)` : "N/A";
  const status = gate.total ? (gate.passed ? "PASS" : "FAIL") : "N/A (no opportunities/baseline)";
  lines.push(`| ${gate.name} | ${actual} | ${gate.minimum}% | ${status} |`);
}
lines.push("");
const markdown = `${lines.join("\n")}\n`;
fs.writeFileSync(path.join(reportDir, "summary.md"), markdown);
if (process.env.GITHUB_STEP_SUMMARY) fs.appendFileSync(process.env.GITHUB_STEP_SUMMARY, markdown);
process.stdout.write(markdown);
if (!payload.coverage_passed) process.exit(1);
