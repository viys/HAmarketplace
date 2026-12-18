"""Verify a reviewed C3 quirk and require exact ZHA device evidence."""

import ast
from dataclasses import dataclass
from hashlib import sha256
from hmac import compare_digest
import os
from pathlib import Path
import re


MAX_QUIRK_BYTES = 256 * 1024
_SHA256 = re.compile(r"[a-f0-9]{64}")
_BUILDER_MODULES = {"zhaquirks.builder", "zigpy.quirks.v2"}
_BUILDER_MUTATORS = {
    "adds", "removes", "replaces", "replaces_cluster_occurrences", "skip_configuration",
    "binary_sensor", "sensor", "number", "select", "switch", "enum", "button",
    "device_automation_triggers", "device_alert", "friendly_name", "applies_to",
}


class QuirkPreflightError(ValueError):
    """A fixed error without a local path or raw source."""


@dataclass(frozen=True)
class EndpointEvidence:
    """Retain the complete declared fingerprint of one non-ZDO endpoint."""

    id: int
    profile_id: int
    device_type: int
    input_clusters: frozenset[int]
    output_clusters: frozenset[int]


@dataclass(frozen=True)
class QuirkTarget:
    """Require a manufacturer, original model, firmware and endpoint signature."""

    manufacturer: str
    model: str
    firmware: frozenset[int]
    endpoints: tuple[EndpointEvidence, ...]
    registrations: frozenset[tuple[str, str]] = frozenset()

    def verify(self, observed: "QuirkTarget") -> None:
        """Block writes when any hardware or firmware evidence is missing or changed."""
        if not self.endpoints or not observed.endpoints or not self.firmware or len(observed.firmware) != 1:
            raise QuirkPreflightError("compatibility_unknown")
        if (self.manufacturer, self.model) != (observed.manufacturer, observed.model):
            raise QuirkPreflightError("incompatible_device")
        if observed.endpoints != self.endpoints or not observed.firmware <= self.firmware:
            raise QuirkPreflightError("incompatible_device")


def _same_directory(path: Path, resolved: Path) -> bool:
    """Accept Windows 8.3 short names; reject symlink/junction redirects."""
    absolute = Path(os.path.abspath(str(path)))
    try:
        if absolute.is_symlink():
            return False
        # A parent symlink means the configured path is not the real directory.
        for parent in absolute.parents:
            if parent.exists() and parent.is_symlink():
                return False
        absolute = absolute.resolve(strict=False)
    except OSError:
        return False
    return resolved == absolute


def quirk_directory_path(value: str | None) -> Path:
    """Validate an absolute configured path; existence is optional at bind time."""
    if not value:
        raise QuirkPreflightError("quirks_not_configured")
    directory = Path(value)
    if not directory.is_absolute() or ".." in directory.parts:
        raise QuirkPreflightError("quirks_not_configured")
    try:
        if directory.exists():
            if not directory.is_dir():
                raise QuirkPreflightError("quirks_not_configured")
            resolved = directory.resolve(strict=True)
            if not _same_directory(directory, resolved):
                raise QuirkPreflightError("quirks_not_configured")
            return resolved
    except OSError:
        raise QuirkPreflightError("quirks_not_configured") from None
    return directory


def configured_directory(value: str | None) -> Path:
    """Use the operator-configured existing directory without following links."""
    directory = quirk_directory_path(value)
    try:
        if not directory.is_dir():
            raise QuirkPreflightError("quirks_not_configured")
        resolved = directory.resolve(strict=True)
        if not _same_directory(directory, resolved):
            raise QuirkPreflightError("quirks_not_configured")
    except OSError:
        raise QuirkPreflightError("quirks_not_configured") from None
    return resolved


def catalog_quirk_target(raw: bytes, expected: set[tuple[str, str]] | None = None) -> QuirkTarget:
    """Read literal registrations without importing the reviewed module."""
    try:
        parsed = ast.parse(raw.decode("utf-8"))
    except (SyntaxError, UnicodeError, RecursionError, ValueError):
        raise QuirkPreflightError("unsafe_quirk") from None
    builders = []
    identities = set()
    for node in ast.walk(parsed):
        if not isinstance(node, ast.Call):
            continue
        direct = isinstance(node.func, ast.Name) and node.func.id == "QuirkBuilder"
        if not direct and not (isinstance(node.func, ast.Attribute)
                               and node.func.attr in {"also_applies_to", "applies_to"}):
            continue
        pair = _declared_pair(*node.args) if len(node.args) == 2 and not node.keywords else None
        if not pair or not all(pair):
            raise QuirkPreflightError("unsafe_quirk")
        if direct:
            builders.append((node.lineno, pair))
        else:
            # Only trust aliases chained to a literal builder in this file.
            root = node.func.value
            while isinstance(root, ast.Call) and isinstance(root.func, ast.Attribute):
                root = root.func.value
            if not (isinstance(root, ast.Call) and isinstance(root.func, ast.Name)
                    and root.func.id == "QuirkBuilder"):
                raise QuirkPreflightError("unsafe_quirk")
        identities.add(pair)
    if not builders:
        raise QuirkPreflightError("unsafe_quirk")
    if expected is not None and (not expected or not expected <= identities):
        raise QuirkPreflightError("incompatible_device")
    manufacturer, model = min(builders)[1]
    return QuirkTarget(manufacturer, model, frozenset(), (), frozenset(identities))


def verify_reviewed_quirk(raw: bytes, *, size: int, artifact_digest: str, reviewed_digest: str, target: QuirkTarget) -> None:
    """Check exact approved bytes and the complete reviewed registration set."""
    if (
        not _SHA256.fullmatch(artifact_digest) or not _SHA256.fullmatch(reviewed_digest)
        or not compare_digest(artifact_digest, reviewed_digest)
    ):
        raise QuirkPreflightError("unreviewed_code")
    if len(raw) != size or not 0 < size <= MAX_QUIRK_BYTES:
        raise QuirkPreflightError("size_mismatch")
    if not compare_digest(sha256(raw).hexdigest(), reviewed_digest):
        raise QuirkPreflightError("hash_mismatch")
    reviewed = catalog_quirk_target(raw)
    if reviewed.registrations != (target.registrations or {(target.manufacturer, target.model)}):
        raise QuirkPreflightError("incompatible_device")


def _declared_pair(manufacturer: ast.AST | None, model: ast.AST | None) -> tuple[str, str] | None:
    """Return a literal manufacturer/model pair and leave dynamic expressions unknown."""
    if (
        isinstance(manufacturer, ast.Constant) and isinstance(manufacturer.value, str) and manufacturer.value
        and isinstance(model, ast.Constant) and isinstance(model.value, str) and model.value
    ):
        return manufacturer.value, model.value
    return None


def custom_quirk_models(tree: ast.Module) -> set[tuple[str, str]]:
    """Find explicit V1 and V2 model declarations in the whole source without loading it."""
    builders = {alias.asname or alias.name for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
                for alias in node.names if alias.name.endswith("QuirkBuilder")}
    result = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            name = (
                node.func.id if isinstance(node.func, ast.Name)
                else node.func.attr if isinstance(node.func, ast.Attribute) else ""
            )
            if name not in builders and not name.endswith("QuirkBuilder") and name not in {"applies_to", "also_applies_to"}:
                continue
            values = {key.arg: key.value for key in node.keywords}
            pair = _declared_pair(
                node.args[0] if node.args else values.get("manufacturer"),
                node.args[1] if len(node.args) > 1 else values.get("model"),
            )
            if pair:
                result.add(pair)
        elif isinstance(node, ast.Dict):
            # Native V1 signatures can list MODELS_INFO or separate manufacturer/model keys.
            fields = {}
            for key, value in zip(node.keys, node.values, strict=True):
                if isinstance(key, ast.Name):
                    fields[key.id] = value
                elif isinstance(key, ast.Attribute):
                    fields[key.attr] = value
                elif isinstance(key, ast.Constant) and isinstance(key.value, str):
                    fields[key.value] = value
            pair = _declared_pair(
                fields.get("SIG_MANUFACTURER", fields.get("manufacturer")),
                fields.get("SIG_MODEL", fields.get("model")),
            )
            if pair:
                result.add(pair)
            models = fields.get("MODELS_INFO", fields.get("SIG_MODELS_INFO", fields.get("models_info")))
            if isinstance(models, (ast.List, ast.Tuple, ast.Set)):
                for item in models.elts:
                    if isinstance(item, (ast.List, ast.Tuple)) and len(item.elts) == 2:
                        pair = _declared_pair(*item.elts)
                        if pair:
                            result.add(pair)
    return result


def is_single_model_quirk(tree: ast.Module, identity: tuple[str, str]) -> bool:
    """Prove one direct, unfiltered builder registration with no other executable definitions."""
    builders = set()
    registration = None
    for statement in tree.body:
        if isinstance(statement, ast.ImportFrom) and statement.level == 0 and statement.module in _BUILDER_MODULES:
            builders.update(alias.asname or alias.name for alias in statement.names if alias.name == "QuirkBuilder")
        elif isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Constant):
            continue
        elif isinstance(statement, ast.Expr) and registration is None and isinstance(statement.value, ast.Call):
            registration = statement.value
        else:
            return False
    if (
        registration is None or registration.args or registration.keywords
        or not isinstance(registration.func, ast.Attribute) or registration.func.attr != "add_to_registry"
    ):
        return False
    # Unrecognized methods can add matching constraints or register another device.
    call = registration.func.value
    while isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute):
        if call.func.attr not in _BUILDER_MUTATORS or any(
            not isinstance(value, ast.Constant) for value in (*call.args, *(kw.value for kw in call.keywords))
        ):
            return False
        if call.func.attr == "applies_to" and (
            len(call.args) != 2 or call.keywords or _declared_pair(*call.args) != identity
        ):
            return False
        call = call.func.value
    return (
        isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id in builders
        and len(call.args) == 2 and not call.keywords and _declared_pair(*call.args) == identity
    )
