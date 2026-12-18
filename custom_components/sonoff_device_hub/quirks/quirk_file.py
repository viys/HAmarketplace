"""Install only immutable owned quirk files in the operator's ZHA directory."""

from contextlib import contextmanager
from hashlib import sha256
import os
from pathlib import Path
import re
import stat
from uuid import uuid4

from .quirk_config import ensure_quirks_directory
from .quirk_preflight import MAX_QUIRK_BYTES, QuirkPreflightError, quirk_directory_path
from ..catalog.registry_schema import is_semver, numeric_version, quirk_version_segment


_IDENTITY = re.compile(
    r"(?:[a-z0-9]+(?:-[a-z0-9]+)*\.[a-z0-9]+(?:-[a-z0-9]+)*|[a-z0-9]+(?:-[a-z0-9]+)*)"
)
_DIGEST = re.compile(r"[a-f0-9]{64}")
# Hub publishes only SemVer module names; other sonoff_hub_* basenames are treated as user files.
_HUB_OWNED_NAME = re.compile(r"sonoff_hub_[a-z0-9_]+_\d+_\d+_\d+\.py")


def is_hub_owned_quirk_filename(name: str) -> bool:
    """Return whether a basename matches the current Hub-managed SemVer module layout."""
    return bool(_HUB_OWNED_NAME.fullmatch(name))


def _quirk_module_prefix(extension_id: str) -> str | None:
    """Return the filename prefix for one extension, or None when the id is not usable."""
    if len(extension_id) > 129 or not _IDENTITY.fullmatch(extension_id):
        return None
    name = extension_id.replace(".", "__").replace("-", "_")
    return f"sonoff_hub_{name}_"


def version_from_quirk_filename(extension_id: str, filename: str) -> str | None:
    """Parse the SemVer embedded in one Hub-owned module basename."""
    prefix = _quirk_module_prefix(extension_id)
    if prefix is None:
        return None
    match = re.fullmatch(rf"{re.escape(prefix)}(\d+)_(\d+)_(\d+)\.py", filename)
    if match is None:
        return None
    version = ".".join(match.groups())
    return version if is_semver(version) else None


def installed_quirk_version(directory: Path, extension_id: str) -> str | None:
    """Read one installed SemVer from the Hub-owned module filename."""
    found = installed_quirk_versions([(extension_id, str(directory))])
    return found.get(extension_id)


def installed_quirk_versions(records: list[tuple[str, str]]) -> dict[str, str]:
    """Resolve filename SemVer values with one directory listing per quirks folder.

    The scripts are not read. One module uses that filename. Several modules for
    the same Quirk use the highest filename SemVer: ZHA inserts each registration
    at the front of the manufacturer and model list, and ``resolve()`` keeps the
    first entry whose filter also passes. These scripts set no filter and no
    firmware bounds, so every copy matches and the highest version is the one in effect.
    """
    grouped: dict[str, list[str]] = {}
    for extension_id, directory in records:
        if isinstance(extension_id, str) and isinstance(directory, str):
            grouped.setdefault(directory, []).append(extension_id)
    versions: dict[str, str] = {}
    for directory, extension_ids in grouped.items():
        found = _list_quirk_files(directory)
        for extension_id in extension_ids:
            prefix = _quirk_module_prefix(extension_id)
            if prefix is None:
                continue
            name = prefix.removeprefix("sonoff_hub_").removesuffix("_")
            version = _choose_filename_version(found.get(name, []))
            if version is not None:
                versions[extension_id] = version
    return versions


def _list_quirk_files(directory: str) -> dict[str, list[tuple[str, Path]]]:
    """Map each normalized extension name to the regular modules in one listing."""
    try:
        folder = quirk_directory_path(directory)
    except QuirkPreflightError:
        return {}
    found: dict[str, list[tuple[str, Path]]] = {}
    try:
        entries = list(folder.iterdir())
    except OSError:
        return {}
    for path in entries:
        match = _HUB_OWNED_NAME.fullmatch(path.name)
        if match is None:
            continue
        try:
            info = path.lstat()
        except OSError:
            continue
        if not stat.S_ISREG(info.st_mode):
            continue
        name, version = _split_quirk_filename(path.name)
        if name is None or version is None:
            continue
        found.setdefault(name, []).append((version, path))
    return found


def _split_quirk_filename(filename: str) -> tuple[str | None, str | None]:
    """Separate the normalized extension name from the trailing SemVer."""
    match = re.fullmatch(r"sonoff_hub_(?P<name>[a-z0-9_]+)_(\d+)_(\d+)_(\d+)\.py", filename)
    if match is None:
        return None, None
    version = ".".join(match.groups()[1:])
    if not is_semver(version):
        return None, None
    return match.group("name"), version


def _choose_filename_version(found: list[tuple[str, Path]]) -> str | None:
    """Return the highest filename SemVer, without reading the module."""
    if not found:
        return None
    return max(found, key=lambda item: numeric_version(item[0]))[0]


class QuirkFile:
    """Address one exact SemVer release by a safe filename and its verified checksum."""

    def __init__(self, directory: Path, extension_id: str, digest: str, *, version: str) -> None:
        """Bind to operator configuration and generate a unique Python module name."""
        if (
            len(extension_id) > 129 or not _IDENTITY.fullmatch(extension_id) or not _DIGEST.fullmatch(digest)
            or not is_semver(version)
        ):
            raise QuirkPreflightError("invalid_request")
        self.directory = quirk_directory_path(str(directory))
        prefix = _quirk_module_prefix(extension_id)
        if prefix is None:
            raise QuirkPreflightError("invalid_request")
        self.filename = f"{prefix}{quirk_version_segment(version)}.py"
        self.digest = digest
        self.version = version

    @property
    def path(self) -> Path:
        """Use only for local provenance checks against the native registry."""
        return self.directory / self.filename

    @contextmanager
    def _open_directory(self):
        """Open the configured tree without following a substituted symlink."""
        if not all(hasattr(os, name) for name in ("O_NOFOLLOW", "O_DIRECTORY", "O_NONBLOCK")):
            raise QuirkPreflightError("target_unavailable")
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        directory = None
        try:
            directory = os.open(self.directory.anchor, flags)
            for component in self.directory.parts[1:]:
                child = os.open(component, flags, dir_fd=directory)
                os.close(directory)
                directory = child
            yield directory
        except FileExistsError:
            raise QuirkPreflightError("ownership_conflict") from None
        except OSError:
            raise QuirkPreflightError("target_unavailable") from None
        finally:
            if directory is not None:
                os.close(directory)

    def _read(self, directory: int, expected: str | None = None) -> bytes | None:
        """Reject special files and read only exact known bytes."""
        try:
            descriptor = os.open(self.filename, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        except FileNotFoundError:
            return None
        with os.fdopen(descriptor, "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise QuirkPreflightError("ownership_conflict")
            data = stream.read(MAX_QUIRK_BYTES + 1)
        if not data or len(data) > MAX_QUIRK_BYTES or sha256(data).hexdigest() != (expected or self.digest):
            raise QuirkPreflightError("ownership_conflict")
        return data

    def read(self) -> bytes | None:
        """Read one existing immutable version for backup or verification."""
        with self._open_directory() as directory:
            return self._read(directory)

    def publish(self, data: bytes, *, replacing: str | None = None) -> None:
        """Publish verified bytes, replacing only a matching managed version on explicit reinstall."""
        if not data or len(data) > MAX_QUIRK_BYTES or sha256(data).hexdigest() != self.digest:
            raise QuirkPreflightError("hash_mismatch")
        self.directory = ensure_quirks_directory(self.directory)
        with self._open_directory() as directory:
            name = f".hub-quirk-{uuid4().hex}.pending"
            descriptor = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o640, dir_fd=directory)
            try:
                with os.fdopen(descriptor, "wb") as stream:
                    stream.write(data)
                    stream.flush()
                    os.fsync(stream.fileno())
                try:
                    if replacing:
                        # Compare against journal ownership immediately before replacing this version.
                        if self._read(directory, replacing) is None:
                            raise QuirkPreflightError("ownership_conflict")
                        os.replace(name, self.filename, src_dir_fd=directory, dst_dir_fd=directory)
                        name = None
                    else:
                        os.link(name, self.filename, src_dir_fd=directory, dst_dir_fd=directory, follow_symlinks=False)
                except FileExistsError:
                    raise QuirkPreflightError("ownership_conflict") from None
            finally:
                if name:
                    os.unlink(name, dir_fd=directory)
            os.fsync(directory)

    def retire(self) -> None:
        """Remove only the exact existing bytes this release owns."""
        with self._open_directory() as directory:
            if self._read(directory) is None:
                raise QuirkPreflightError("ownership_conflict")
            os.unlink(self.filename, dir_fd=directory)
            os.fsync(directory)
