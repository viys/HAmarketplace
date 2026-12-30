"""Call the GitHub REST API with the workflow token."""

from __future__ import annotations

import json
import os
from urllib.error import HTTPError
from urllib.request import Request, urlopen


def github_request(method: str, route: str, payload: dict | None = None) -> dict | list | None:
    """Send one GitHub API request and decode a JSON response."""
    token = os.environ["GITHUB_TOKEN"]
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    request = Request(
        f"https://api.github.com/{route.lstrip('/')}",
        data=data,
        method=method,
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "User-Agent": "sonoff-device-hub-pr-bot",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    try:
        with urlopen(request) as response:
            raw = response.read()
    except HTTPError as error:
        detail = error.read().decode("utf-8", "replace")
        raise RuntimeError(f"GitHub API {method} {route} failed: {error.code} {detail}") from error
    return json.loads(raw) if raw else None


def paginate(route: str) -> list:
    """Collect every page of a GitHub list endpoint."""
    items = []
    page = 1
    separator = "&" if "?" in route else "?"
    while True:
        batch = github_request("GET", f"{route}{separator}per_page=100&page={page}")
        if not isinstance(batch, list) or not batch:
            break
        items.extend(batch)
        if len(batch) < 100:
            break
        page += 1
    return items


def paginate_wrapped(route: str, key: str) -> list:
    """Collect every page of a GitHub endpoint that wraps the list in an object."""
    items = []
    page = 1
    separator = "&" if "?" in route else "?"
    while True:
        payload = github_request("GET", f"{route}{separator}per_page=100&page={page}")
        batch = payload.get(key) if isinstance(payload, dict) else None
        if not isinstance(batch, list) or not batch:
            break
        items.extend(batch)
        if len(batch) < 100:
            break
        page += 1
    return items
