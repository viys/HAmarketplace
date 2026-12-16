"""Safely inspect and replace one Hub-owned automation blueprint."""

from contextlib import contextmanager
from hashlib import sha256
import os
from pathlib import Path
import re
import stat
from uuid import uuid4

from .blueprint_artifact import MAX_ARTIFACT_BYTES


NAMESPACE = "sonoff_device_hub"
# Catalog blueprint ids, for example door_window_link_tp_wgzba.
_TARGET_ID = re.compile(r"[a-z0-9]+(?:_[a-z0-9]+)*")
_DIRECTORY_FLAGS = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)


class TargetError(ValueError):
    """A safe target conflict or unsupported filesystem result."""


class BlueprintTarget:
    """Access one deterministic filename relative to the active HA config root."""

    def __init__(self, config_root: Path, extension_id: str) -> None:
        """Reject arbitrary filenames before opening any directories."""
        if len(extension_id) > 129 or not _TARGET_ID.fullmatch(extension_id):
            raise TargetError("invalid_request")
        self.root = config_root
        self.filename = extension_id + ".yaml"
        self.relative_path = f"{NAMESPACE}/{self.filename}"

    @contextmanager
    def _directory(self, *, create: bool = False):
        """Open only real child directories without following replaceable symlinks."""
        if not all(hasattr(os, flag) for flag in ("O_DIRECTORY", "O_NOFOLLOW", "O_NONBLOCK")):
            raise TargetError("target_unavailable")
        directory = None
        try:
            # HA supplies the trusted config root. Everything beneath it is checked.
            directory = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY)
            for component in ("blueprints", "automation", NAMESPACE):
                if create:
                    try:
                        os.mkdir(component, mode=0o750, dir_fd=directory)
                    except FileExistsError:
                        pass
                child = os.open(component, _DIRECTORY_FLAGS, dir_fd=directory)
                os.close(directory)
                directory = child
            yield directory
        finally:
            if directory is not None:
                os.close(directory)

    def _read(self, directory: int) -> bytes | None:
        """Read bounded bytes from a regular file and refuse links or special files."""
        try:
            descriptor = os.open(self.filename, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        except FileNotFoundError:
            return None
        with os.fdopen(descriptor, "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise TargetError("ownership_conflict")
            body = stream.read(MAX_ARTIFACT_BYTES + 1)
        if len(body) > MAX_ARTIFACT_BYTES:
            raise TargetError("ownership_conflict")
        return body

    def read(self) -> bytes | None:
        """Inspect a planned target without creating parent directories."""
        try:
            with self._directory() as directory:
                return self._read(directory)
        except FileNotFoundError:
            return None
        except OSError:
            raise TargetError("target_unavailable") from None

    def write(self, data: bytes | None, *, expected_sha256: str | None) -> None:
        """Apply a compare-and-write, using no-clobber creation for first install."""
        if data is not None and not 0 < len(data) <= MAX_ARTIFACT_BYTES:
            raise TargetError("unsafe_artifact")
        try:
            with self._directory(create=data is not None and expected_sha256 is None) as directory:
                if data is None:
                    current = self._read(directory)
                    if current is None or sha256(current).hexdigest() != expected_sha256:
                        raise TargetError("plan_changed")
                    os.unlink(self.filename, dir_fd=directory)
                else:
                    self._replace(directory, data, expected_sha256)
                os.fsync(directory)
        except FileExistsError:
            raise TargetError("ownership_conflict") from None
        except OSError:
            raise TargetError("target_unavailable") from None

    def _replace(self, directory: int, data: bytes, expected: str | None) -> None:
        """Write a private sibling and compare the target immediately before commit."""
        temporary = f".hub-{uuid4().hex}.tmp"
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        descriptor = os.open(temporary, flags, 0o640, dir_fd=directory)
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            if expected is None:
                # The link fails if a user installs their own file after the plan.
                os.link(temporary, self.filename, src_dir_fd=directory, dst_dir_fd=directory, follow_symlinks=False)
            else:
                current = self._read(directory)
                if current is None or sha256(current).hexdigest() != expected:
                    raise TargetError("plan_changed")
                os.replace(temporary, self.filename, src_dir_fd=directory, dst_dir_fd=directory)
        finally:
            try:
                os.unlink(temporary, dir_fd=directory)
            except FileNotFoundError:
                pass
