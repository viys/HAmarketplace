"""Resolve curated extensions repository + git ref for catalog and blueprint downloads."""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any
from urllib.parse import urlsplit

from ..runtime.const import (
    CONF_EXTENSIONS_REF,
    CONF_EXTENSIONS_REPOSITORY,
    DEFAULT_EXTENSIONS_REF,
    DEFAULT_EXTENSIONS_REPOSITORY,
)

_OWNER_REPO = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_REF = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,127}$")
_PATH = re.compile(r"^[A-Za-z0-9_]+(?:/[A-Za-z0-9._-]+)+\.ya?ml$")


class SourceError(ValueError):
    """Invalid configured extensions repository or ref."""


def normalize_repository(value: str) -> str:
    """Accept owner/repo or a github.com URL and return owner/repo."""
    text = value.strip().rstrip("/")
    if _OWNER_REPO.fullmatch(text):
        return text
    parsed = urlsplit(text if "://" in text else f"https://{text}")
    if parsed.netloc not in {"github.com", "www.github.com"}:
        raise SourceError("invalid_extensions_repository")
    parts = [part for part in parsed.path.split("/") if part]
    if len(parts) < 2:
        raise SourceError("invalid_extensions_repository")
    repo = f"{parts[0]}/{parts[1].removesuffix('.git')}"
    if not _OWNER_REPO.fullmatch(repo):
        raise SourceError("invalid_extensions_repository")
    return repo


def normalize_ref(value: str) -> str:
    """Accept a branch, tag, or commit-ish ref for raw.githubusercontent.com."""
    text = value.strip().lstrip("/")
    if not text or not _REF.fullmatch(text) or ".." in text.split("/"):
        raise SourceError("invalid_extensions_ref")
    return text


@dataclass(frozen=True)
class ExtensionsSource:
    """Where Hub reads catalog JSON and blueprint/quirk artifacts.

    Retarget production defaults in ``const.DEFAULT_HUB_REPOSITORY``,
    ``DEFAULT_EXTENSIONS_REPOSITORY``, and ``DEFAULT_EXTENSIONS_REF`` (see
    comments there). All URL builders and the native blueprint folder name
    (``blueprint_owner``) follow ``repository``+``ref``.
    """

    repository: str
    ref: str

    @classmethod
    def from_entry(cls, entry: Any | None = None) -> ExtensionsSource:
        """Read options with production defaults from ``const``."""
        options = getattr(entry, "options", None) or {}
        repository = normalize_repository(
            str(options.get(CONF_EXTENSIONS_REPOSITORY, DEFAULT_EXTENSIONS_REPOSITORY))
        )
        ref = normalize_ref(str(options.get(CONF_EXTENSIONS_REF, DEFAULT_EXTENSIONS_REF)))
        return cls(repository, ref)

    def blueprint_url(self, source_path: str) -> str:
        """Raw URL for one blueprint path on the configured tree."""
        if not _PATH.fullmatch(source_path) or any(part in {".", ".."} for part in source_path.split("/")):
            raise SourceError("invalid_source_path")
        return f"https://raw.githubusercontent.com/{self.repository}/{self.ref}/{source_path}"

    @property
    def blueprint_owner(self) -> str:
        """GitHub owner of the configured repository.

        A catalog Blueprint is stored under the folder selected by its import URL.
        This owner is used when that URL is missing, and as the journal key when
        Home Assistant stored the file under this owner. With production defaults
        it equals ``DEFAULT_EXTENSIONS_OWNER``. It is not the Hub domain
        ``sonoff_device_hub``.
        """
        return self.repository.split("/", 1)[0]

    @property
    def repository_name(self) -> str:
        """Repo name segment of ``owner/repo`` (UI display; not a download URL)."""
        return self.repository.split("/", 1)[1]
