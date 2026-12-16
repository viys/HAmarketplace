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
from ..catalog.registry_schema import is_semver, quirk_version_segment


_IDENTITY = re.compile(
    r"(?:[a-z0-9]+(?:-[a-z0-9]+)*\.[a-z0-9]+(?:-[a-z0-9]+)*|[a-z0-9]+(?:-[a-z0-9]+)*)"
)
_DIGEST = re.compile(r"[a-f0-9]{64}")
# Hub publishes only SemVer module names; other sonoff_hub_* basenames are treated as user files.
_HUB_OWNED_NAME = re.compile(r"sonoff_hub_[a-z0-9_]+_\d+_\d+_\d+\.py")


def is_hub_owned_quirk_filename(name: str) -> bool:
    """Return whether a basename matches the current Hub-managed SemVer module layout."""
    return bool(_HUB_OWNED_NAME.fullmatch(name))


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
        name = extension_id.replace(".", "__").replace("-", "_")
        self.filename = f"sonoff_hub_{name}_{quirk_version_segment(version)}.py"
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

    def _read(self, directory: int) -> bytes | None:
        """Reject special files and read only exact known bytes."""
        try:
            descriptor = os.open(self.filename, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        except FileNotFoundError:
            return None
        with os.fdopen(descriptor, "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise QuirkPreflightError("ownership_conflict")
            data = stream.read(MAX_QUIRK_BYTES + 1)
        if not data or len(data) > MAX_QUIRK_BYTES or sha256(data).hexdigest() != self.digest:
            raise QuirkPreflightError("ownership_conflict")
        return data

    def read(self) -> bytes | None:
        """Read one existing immutable version for backup or verification."""
        with self._open_directory() as directory:
            return self._read(directory)

    def publish(self, data: bytes) -> None:
        """Expose verified bytes to native ZHA without overwriting an existing module."""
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
                    os.link(name, self.filename, src_dir_fd=directory, dst_dir_fd=directory, follow_symlinks=False)
                except FileExistsError:
                    raise QuirkPreflightError("ownership_conflict") from None
            finally:
                os.unlink(name, dir_fd=directory)
            os.fsync(directory)

    def retire(self) -> None:
        """Remove only the exact existing bytes this release owns."""
        with self._open_directory() as directory:
            if self._read(directory) is None:
                raise QuirkPreflightError("ownership_conflict")
            os.unlink(self.filename, dir_fd=directory)
            os.fsync(directory)
