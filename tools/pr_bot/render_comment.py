"""Render one pull request comment with the Local ZIP link and coverage reports."""

from __future__ import annotations

import argparse
import html
import json
from pathlib import Path
import re
import sys

MARKER = "<!-- sonoff-device-hub-pr-bot -->"
PACKAGE_NAME = re.compile(r"^sonoff-extensions-local-[0-9]{8}T[0-9]{6}Z(?:-[0-9]+)?\.zip$")
SUMMARY_LIMIT = 12000
PACKAGE_REASONS = {
    "package_all": "Packaged because PR_PACKAGE_ALL is on.",
    "extensions_only": "Packaged because every changed path is under extensions/.",
    "no_extensions": "No Local ZIP: this pull request does not change extensions/.",
    "mixed": "No Local ZIP: this pull request changes extensions/ and other paths.",
    "empty": "No Local ZIP: the pull request diff is empty.",
    "skipped": "No Local ZIP: packaging was skipped.",
    "failed": "Packaging failed. Check the package-extensions job logs.",
}


def escape(value: object) -> str:
    """Keep artifact text from breaking the comment HTML or Markdown."""
    return html.escape(str(value), quote=True)


def package_download_name(package: dict) -> str:
    """Keep the timestamped Local ZIP name and reject any other artifact filename."""
    name = Path(str(package.get("filename") or "")).name
    return name if PACKAGE_NAME.fullmatch(name) else "extensions ZIP"


def load_json(path: Path) -> dict | None:
    """Read one artifact JSON object, ignoring missing or invalid files."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def load_text(path: Path) -> str | None:
    """Read one artifact text report, ignoring missing files."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return None
    return text if text.strip() else None


def coverage_section(title: str, report: dict | None, summary: str | None, artifact_url: str | None) -> list[str]:
    """Render one coverage report from trusted JSON, then the uploaded summary text."""
    lines = [f"### {title}", ""]
    if not report or not isinstance(report.get("gates"), list):
        lines.append("- Coverage report unavailable.")
        if artifact_url:
            lines.append(f"- Full report: [{escape(title)}]({escape(artifact_url)})")
        return lines
    tests = report.get("tests_passed")
    if isinstance(tests, bool):
        ran = report.get("tests_run")
        suffix = f" ({ran} tests)" if isinstance(ran, int) else ""
        lines.append(f"- Tests: **{'PASS' if tests else 'FAIL'}**{suffix}")
    result = "PASS" if report.get("coverage_passed") else "FAIL"
    lines.append(f"- Coverage: **{result}**")
    for gate in report["gates"]:
        if not isinstance(gate, dict):
            continue
        name = escape(gate.get("name", "gate"))
        total = gate.get("total") or 0
        if not total:
            lines.append(f"- {name}: N/A")
            continue
        percentage = gate.get("percentage")
        shown = f"{percentage:.1f}%" if isinstance(percentage, (int, float)) else "N/A"
        status = "PASS" if gate.get("passed") else "FAIL"
        covered = gate.get("covered")
        count = f"{covered}/{total} " if isinstance(covered, int) else ""
        lines.append(f"- {name}: {count}{shown} {status}")
    if artifact_url:
        lines.append(f"- Full report: [{escape(title)}]({escape(artifact_url)})")
    if summary:
        # Fence the uploaded Markdown so a pull request cannot inject comment markup.
        text = summary.replace("```", "'''").rstrip()
        if len(text) > SUMMARY_LIMIT:
            text = text[:SUMMARY_LIMIT].rstrip() + "\n... truncated; open the full report artifact."
        lines += ["", "```", text, "```"]
    return lines


def render_comment(
    *,
    head: str,
    run_url: str,
    blueprint: dict | None,
    dashboard: dict | None,
    blueprint_summary: str | None,
    dashboard_summary: str | None,
    package: dict | None,
    package_url: str | None,
    blueprint_url: str | None,
    dashboard_url: str | None,
) -> str:
    """Build the maintainer comment for the current pull request head."""
    lines = [
        MARKER,
        f"## Pull request package and coverage for `{escape(head[:12])}`",
        "",
        f"CI run: {escape(run_url)}",
        "",
        "### Local ZIP",
        "",
    ]
    package = package or {}
    reason = str(package.get("reason") or "skipped")
    lines.append(f"- {escape(PACKAGE_REASONS.get(reason, reason))}")
    if package.get("packaged") and package_url:
        digest = escape(package.get("sha256") or "")
        lines += [
            f"- Download: [{escape(package_download_name(package))}]({escape(package_url)})",
            f"- SHA-256: `{digest}`",
            "- This is a developer Local ZIP, not a production catalog.",
            "- Enable `sonoff_device_hub: developer: true` or `SONOFF_DEVICE_HUB_DEVELOPER=1`, then upload it from Catalog source.",
            "- After activation, Blueprint YAML is public. Installed Quirk Python and Dashboard JS can run.",
            "- GitHub artifact download requires a signed-in account with repository read access.",
        ]
    elif package.get("packaged"):
        lines.append("- The package was built, but the artifact link is unavailable.")
    lines += [""] + coverage_section("Blueprint coverage", blueprint, blueprint_summary, blueprint_url)
    lines += [""] + coverage_section("Dashboard coverage", dashboard, dashboard_summary, dashboard_url)
    return "\n".join(lines) + "\n"


def first_existing(*paths: Path) -> Path | None:
    """Return the first path that exists."""
    return next((path for path in paths if path.is_file()), None)


def main() -> int:
    """Write the comment body from a directory of downloaded CI artifacts."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifacts", type=Path, required=True)
    parser.add_argument("--head", required=True)
    parser.add_argument("--run-url", required=True)
    parser.add_argument("--package-url")
    parser.add_argument("--blueprint-url")
    parser.add_argument("--dashboard-url")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    blueprint_json = first_existing(
        args.artifacts / "blueprint-coverage" / "coverage.json",
        args.artifacts / "coverage.json",
    )
    dashboard_json = first_existing(args.artifacts / "dashboard-coverage" / "coverage.json")
    blueprint_md = first_existing(
        args.artifacts / "blueprint-coverage" / "summary.md",
        args.artifacts / "summary.md",
    )
    dashboard_md = first_existing(args.artifacts / "dashboard-coverage" / "summary.md")
    body = render_comment(
        head=args.head,
        run_url=args.run_url,
        blueprint=load_json(blueprint_json) if blueprint_json else None,
        dashboard=load_json(dashboard_json) if dashboard_json else None,
        blueprint_summary=load_text(blueprint_md) if blueprint_md else None,
        dashboard_summary=load_text(dashboard_md) if dashboard_md else None,
        package=load_json(args.artifacts / "package.json")
        or load_json(args.artifacts / "extensions-package" / "package.json"),
        package_url=args.package_url,
        blueprint_url=args.blueprint_url,
        dashboard_url=args.dashboard_url,
    )
    args.output.write_text(body, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
