/** Print dashboard Node tests in the same failure layout and colors as unittest. */

const RESET = "\x1b[0m";
const GREEN = "\x1b[32m";
const RED = "\x1b[31m";
const BOLD_RED = "\x1b[1;31m";

function useColor() {
  if (process.env.NO_COLOR) return false;
  if (process.env.FORCE_COLOR && process.env.FORCE_COLOR !== "0") return true;
  return Boolean(process.stdout.isTTY);
}

function stripAnsi(text) {
  return String(text).replace(/\x1b\[[0-9;]*m/g, "");
}

function paint(code, text) {
  return useColor() ? `${code}${text}${RESET}` : text;
}

function isLeafTest(event) {
  return event.data?.details?.type === "test" && event.data.nesting > 0;
}

function errorCause(error) {
  return error?.cause && typeof error.cause === "object" ? error.cause : error;
}

function failureKind(error) {
  const cause = errorCause(error);
  return cause?.name === "AssertionError" || cause?.code === "ERR_ASSERTION" ? "FAIL" : "ERROR";
}

function normalizePath(filePath) {
  return filePath.replace(/^file:\/\/\//, "").replace(/^file:\/\//, "").replaceAll("/", "\\");
}

function formatTrace(data, error) {
  const cause = errorCause(error);
  const stack = stripAnsi(cause?.stack || error?.stack || "");
  const frames = stack.split("\n").slice(1)
    .map((line) => line.trim())
    .filter((line) => line.startsWith("at ")
      && !line.includes("node:internal")
      && !line.includes("node:async_hooks"));
  const lines = ["Traceback (most recent call last):"];
  for (const frame of frames) {
    const withName = /^at\s+(?:async\s+)?(.+?)\s+\((.+):(\d+):(\d+)\)$/.exec(frame);
    const bare = /^at\s+(.+):(\d+):(\d+)$/.exec(frame);
    if (withName) {
      lines.push(`  File "${normalizePath(withName[2])}", line ${withName[3]}, in ${withName[1]}`);
    } else if (bare) {
      lines.push(`  File "${normalizePath(bare[1])}", line ${bare[2]}, in ${data.name}`);
    } else {
      lines.push(`  ${frame}`);
    }
  }
  if (!frames.length && data.file) {
    lines.push(`  File "${data.file}", line ${data.line}, in ${data.name}`);
  }
  const message = stripAnsi(cause?.message || error?.message || "test failed").trim();
  lines.push(`${cause?.name || "Error"}: ${message}`);
  return lines.join("\n");
}

function formatFailure(data) {
  const error = data.details?.error;
  const cause = errorCause(error);
  const kind = failureKind(error);
  const file = data.file || "";
  const stem = file.replace(/^.*[\\/]/, "").replace(/\.test\.mjs$/, "");
  const message = stripAnsi(cause?.message || error?.message || "test failed").split("\n")[0];
  return [
    "======================================================================",
    `${paint(RED, kind)}${paint(BOLD_RED, `: ${data.name} (${stem}.${data.name})`)}`,
    message,
    "----------------------------------------------------------------------",
    formatTrace(data, error),
    "",
  ].join("\n");
}

export default async function* unittestReporter(source) {
  const failures = [];
  let summary = { counts: { tests: 0, failed: 0, passed: 0 }, duration_ms: 0 };
  for await (const event of source) {
    if (event.type === "test:pass" && isLeafTest(event)) {
      yield `${event.data.name} ... ${paint(GREEN, "ok")}\n`;
    } else if (event.type === "test:fail" && isLeafTest(event)) {
      failures.push(event.data);
      yield `${event.data.name} ... ${paint(RED, failureKind(event.data.details?.error))}\n`;
    } else if (event.type === "test:summary" && !event.data.file) {
      summary = event.data;
    } else if (event.type === "test:stdout" || event.type === "test:stderr") {
      if (event.data?.message) yield `${event.data.message}\n`;
    }
  }
  for (const failure of failures) yield `${formatFailure(failure)}\n`;
  const ran = summary.counts?.tests ?? failures.length;
  const seconds = ((summary.duration_ms || 0) / 1000).toFixed(3);
  yield "----------------------------------------------------------------------\n";
  yield `Ran ${ran} tests in ${seconds}s\n\n`;
  if (summary.counts?.failed) {
    const failed = summary.counts.failed;
    const errors = failures.filter((item) => failureKind(item.details?.error) === "ERROR").length;
    const fails = failed - errors;
    const parts = [];
    if (fails) parts.push(paint(BOLD_RED, `failures=${fails}`));
    if (errors) parts.push(paint(BOLD_RED, `errors=${errors}`));
    yield `${paint(BOLD_RED, "FAILED")} (${parts.join(", ") || paint(BOLD_RED, `failures=${failed}`)})\n`;
  } else {
    yield `${paint(GREEN, "OK")}\n`;
  }
}
