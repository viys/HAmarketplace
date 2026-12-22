"""Resolve the public sources consumed by the catalog generator."""

from __future__ import annotations

from http.client import IncompleteRead
import json
import os
from pathlib import Path
import re
import sys
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

# Load the single contract without importing HA or the integration entrypoint.
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "custom_components/sonoff_device_hub/catalog"))
from catalog_contract import unique_json_object, validate_catalog

# The preflight module uses only the standard library and never loads a Quirk.
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "custom_components/sonoff_device_hub/quirks"))
from quirk_preflight import MAX_QUIRK_BYTES, QuirkPreflightError, catalog_quirk_target

MAX_DOWNLOAD = 1024 * 1024
DOWNLOAD_ATTEMPTS = 8
REPOSITORY = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9][A-Za-z0-9._-]{0,99}")
RELEASE_TAG = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
SEMVER = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+")


def _content_length(response) -> int | None:
    """Return a declared body length, or None when the response omitted it."""
    declared = response.headers.get("Content-Length")
    if declared is None:
        return None
    if not str(declared).isdigit():
        raise ValueError("invalid content length")
    return int(declared)


def _range_total(response) -> int | None:
    """Return the complete object size from a 206 Content-Range header."""
    header = response.headers.get("Content-Range") or ""
    _, _, total = header.rpartition("/")
    if not total.isdigit():
        return None
    return int(total)


def _read_available(response, limit: int) -> bytes:
    """Read until limit, EOF, or a dropped TLS read. A short chunk is not EOF."""
    chunks = []
    total = 0
    while total < limit:
        try:
            chunk = response.read(limit - total)
        except IncompleteRead as error:
            if error.partial:
                chunks.append(error.partial)
            break
        except OSError:
            if not chunks:
                raise
            break
        if not chunk:
            break
        chunks.append(chunk)
        total += len(chunk)
    return b"".join(chunks)


def download(url: str, headers: dict | None = None) -> bytes:
    """Read one bounded response, resuming when a transfer stops early."""
    # raw.githubusercontent.com accepts Range, so a short SSL read can continue.
    collected = bytearray()
    expected = None
    last_error = None
    base_headers = {"Cache-Control": "no-cache", **(headers or {})}
    for _ in range(DOWNLOAD_ATTEMPTS):
        request_headers = dict(base_headers)
        if collected:
            request_headers["Range"] = f"bytes={len(collected)}-"
        try:
            with urlopen(Request(url, headers=request_headers), timeout=25) as response:
                if response.status == 200 and collected:
                    collected.clear()
                length = _content_length(response)
                if response.status == 206:
                    if (total := _range_total(response)) is not None:
                        expected = total
                elif length is not None:
                    expected = length
                if expected == 0 or (expected is not None and expected > MAX_DOWNLOAD):
                    raise ValueError(f"invalid response size: {url}")
                piece_limit = length if length is not None else MAX_DOWNLOAD + 1 - len(collected)
                collected.extend(_read_available(response, max(0, piece_limit)))
        except HTTPError as error:
            if error.code == 416 and collected:
                collected.clear()
                continue
            raise
        except (IncompleteRead, OSError, TimeoutError) as error:
            last_error = error
            continue
        if len(collected) > MAX_DOWNLOAD:
            raise ValueError(f"invalid response size: {url}")
        if expected is not None and len(collected) == expected and collected:
            return bytes(collected)
        if expected is None and collected:
            return bytes(collected)
        last_error = ValueError(f"incomplete response: {url}")
    raise ValueError(f"incomplete response: {url}") from last_error


def github_api(route: str) -> dict | list:
    """Fetch GitHub metadata. Send credentials only to the GitHub API."""
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "sonoff-catalog-generator"}
    if token := os.environ.get("GH_TOKEN"):
        headers["Authorization"] = f"Bearer {token}"
    return json.loads(download(f"https://api.github.com/{route}", headers))


def quirk_artifact(key: str, entry: dict) -> str:
    """Return the fixed Pages path for a Quirk. The version stays in the catalog entry."""
    if not isinstance(entry, dict):
        raise ValueError(f"invalid quirk entry: {key}")
    return f"quirks/{key}/quirk.py"


def pages_relative(base: str, url: object) -> str | None:
    """Return a URL's path under one Pages prefix. Other hosts and preview paths are not hosted here."""
    prefix = base.rstrip("/") + "/"
    if not isinstance(url, str) or not url.startswith(prefix):
        return None
    relative = url[len(prefix):]
    path = Path(relative)
    if (
        not relative or path.is_absolute() or ".." in path.parts
        or relative == "preview" or relative.startswith("preview/")
    ):
        return None
    return relative


def resolve_quirk(key: str, source: dict, models: set[tuple[str, str]], *, include_url: bool = False) -> tuple[dict, bytes]:
    """Verify that a Quirk belongs to the declared PR or branch, then read its pin."""
    repo, commit, file = (source[name] for name in ("repository", "commit", "file"))
    pr, branch = source.get("pr"), source.get("branch")
    if (
        source.keys() - {"version", "repository", "commit", "file", "pr", "branch"}
        or not REPOSITORY.fullmatch(repo)
        or not re.fullmatch(r"[0-9a-f]{40}", commit)
        or not re.fullmatch(r"[a-zA-Z0-9_-]+(?:/[a-zA-Z0-9_-]+)+\.py", file)
        or ("pr" in source) == ("branch" in source)
        or not models
    ):
        raise ValueError(f"invalid Quirk source or device reference: {key}")
    if "pr" in source:
        if type(pr) is not int or pr < 1:
            raise ValueError(f"invalid Quirk PR: {key}")
        head = github_api(f"repos/{repo}/pulls/{pr}")["head"]
        # GitHub's PR commit endpoint returns at most 250 commits.
        if head["sha"] != commit and not any(
            item["sha"] == commit
            for page in range(1, 4)
            for item in github_api(f"repos/{repo}/pulls/{pr}/commits?per_page=100&page={page}")
        ):
            raise ValueError(f"Quirk commit does not belong to PR {pr}: {key}")
        repo = (head.get("repo") or {}).get("full_name", "")
        if not REPOSITORY.fullmatch(repo):
            raise ValueError(f"Quirk PR head repository is unavailable: {key}")
    else:
        if not isinstance(branch, str) or not branch:
            raise ValueError(f"invalid Quirk branch: {key}")
        head_sha = github_api(f"repos/{repo}/branches/{quote(branch, safe='')}")["commit"]["sha"]
        if head_sha != commit and github_api(f"repos/{repo}/compare/{commit}...{head_sha}")["status"] != "ahead":
            raise ValueError(f"Quirk commit does not belong to branch {branch}: {key}")

    url = f"https://raw.githubusercontent.com/{repo}/{commit}/{file}"
    raw = download(url)
    check_registration(key, raw, models)
    entry = {"version": source["version"]}
    if include_url:
        entry["download_url"] = url
    return entry, raw


def check_registration(key: str, raw: bytes, models: set[tuple[str, str]]) -> None:
    """Apply the Hub's install checks to upstream pins and local overrides."""
    # Reject oversized overrides before parsing their syntax tree.
    if not 0 < len(raw) <= MAX_QUIRK_BYTES:
        raise ValueError(f"invalid Quirk size: {key}")
    try:
        catalog_quirk_target(raw, models)
    except QuirkPreflightError as error:
        reason = "missing target identities" if str(error) == "incompatible_device" else "unsupported or dynamic registration"
        raise ValueError(f"Quirk {key}: {reason}") from error


def check_quirk_overlaps(quirks: dict, files: dict[str, bytes]) -> None:
    """Reject cross-file collisions, including aliases absent from the device list."""
    owners = {}
    for key, entry in quirks.items():
        # Include unchanged Pages artifacts as well as freshly resolved pins.
        raw = files[quirk_artifact(key, entry)]
        for identity in sorted(catalog_quirk_target(raw).registrations):
            if identity in owners:
                raise ValueError(f"duplicate Quirk registration {identity}: {owners[identity]} and {key}")
            owners[identity] = key


def resolve_card(key: str, source: dict, previous: dict, root: Path) -> dict:
    """Resolve a card release, retaining a compatible previous result on failure."""
    card = {"id": key, **source}
    asset = card.get("asset", f"{key}.js")
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", key) or not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,95}\.js", asset):
        raise ValueError(f"invalid dashboard file identity: {key}")
    # Preserve the normalized asset name in the v2 publication during migration.
    card["asset"] = asset
    if "repository" not in card:
        module = root / "dashboard" / "sonoff" / asset
        version = source.get("version")
        if not isinstance(version, str) or not SEMVER.fullmatch(version):
            raise ValueError(f"{module}: declare a SemVer version in the dashboard catalog")
        if not module.is_file() or not 0 < module.stat().st_size <= MAX_DOWNLOAD:
            raise ValueError(f"missing or invalid local card: {module}")
        return {**card, "version": version}

    repo = card["repository"]
    if not REPOSITORY.fullmatch(repo) or "release" in source or "version" in source:
        raise ValueError(f"invalid third-party card source: {key}")
    release = None
    try:
        latest = github_api(f"repos/{repo}/releases/latest")
        tag = latest["tag_name"]
        if latest["draft"] or latest["prerelease"] or not RELEASE_TAG.fullmatch(tag) or tag in card.get("blocked_tags", []):
            raise ValueError("no allowed stable release")
        url = f"https://github.com/{repo}/releases/download/{tag}/{asset}"
        matching = [item for item in latest["assets"] if item["name"] == asset and item["browser_download_url"] == url]
        if len(matching) != 1 or not 0 < matching[0]["size"] <= MAX_DOWNLOAD:
            raise ValueError(f"missing or invalid asset {asset}")
        release = {"id": latest["id"], "tag": tag, "url": url}
    except (OSError, ValueError, KeyError, TypeError) as exc:
        # Only reuse an asset when its curated source matches the current declaration.
        same_source = all(card.get(field) == previous.get(field) for field in ("repository", "asset", "element"))
        if same_source and (old := previous.get("release")) and old["tag"] not in card.get("blocked_tags", []):
            release = old
        elif (old_url := previous.get("download_url")):
            # A prior v3 entry can supply a fallback only for the same curated asset.
            prefix = f"https://github.com/{repo}/releases/download/"
            tag, _, filename = old_url.removeprefix(prefix).partition("/")
            if (old_url.startswith(prefix) and filename == asset and RELEASE_TAG.fullmatch(tag)
                    and tag not in card.get("blocked_tags", [])):
                release = {"tag": tag, "url": old_url}
        print(f"WARNING: {key}: latest release not refreshed ({exc})", file=sys.stderr)
    card["release"] = release
    if release and SEMVER.fullmatch(version := release["tag"].removeprefix("v")):
        card["version"] = version
    return card
