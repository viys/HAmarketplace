"""Check the C2 parser and pinned Home Assistant blueprint schema together."""

from hashlib import sha256
from pathlib import Path
import unittest

from custom_components.sonoff_device_hub.blueprints.blueprint_artifact import (
    ArtifactError, blueprint_hub_version, check_blueprint_source, verify_blueprint,
)


FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "blueprints"
INERT = (FIXTURES / "v1.yaml").read_bytes()


class BlueprintArtifactTests(unittest.TestCase):
    """Reject unsafe or changed bytes before any installation is attempted."""

    def test_valid(self) -> None:
        """Accept an inert blueprint with normal native input substitution."""
        bp = verify_blueprint(INERT, size=len(INERT), digest=sha256(INERT).hexdigest())
        self.assertEqual(bp.domain, "automation")
        self.assertEqual(bp.inputs["note"]["default"], "synthetic")
        newer = (FIXTURES / "v2.yaml").read_bytes()
        updated = verify_blueprint(newer, size=len(newer), digest=sha256(newer).hexdigest())
        self.assertEqual(updated.inputs, bp.inputs)

    def test_curated_origin(self) -> None:
        """Reject URLs that do not match the configured repository/ref + path."""
        from custom_components.sonoff_device_hub.runtime.const import (
            DEFAULT_EXTENSIONS_OWNER,
            DEFAULT_EXTENSIONS_REF,
            DEFAULT_EXTENSIONS_REPOSITORY,
        )
        from custom_components.sonoff_device_hub.catalog.extensions_source import ExtensionsSource

        source = ExtensionsSource(DEFAULT_EXTENSIONS_REPOSITORY, DEFAULT_EXTENSIONS_REF)
        path = "blueprints/automation/sonoff/fixture.yaml"
        url = source.blueprint_url(path)
        check_blueprint_source(url, path, source)
        for bad, source_path in (
            (url.replace(f"/{DEFAULT_EXTENSIONS_OWNER}/", "/another/"), path),
            (url.replace("https:", "http:"), path),
            (url + "?foo=bar", path),
            (url.replace(f"/{DEFAULT_EXTENSIONS_REF}/", "/main/"), path),
            (url, "blueprints/../fixture.yaml"),
        ):
            with self.assertRaisesRegex(ArtifactError, "^unsafe_artifact_source$"):
                check_blueprint_source(bad, source_path, source)

    def test_identity(self) -> None:
        """Reject wrong length and any modified bytes."""
        with self.assertRaisesRegex(ArtifactError, "^size_mismatch$"):
            verify_blueprint(INERT, size=len(INERT) + 1, digest=sha256(INERT).hexdigest())
        with self.assertRaisesRegex(ArtifactError, "^hash_mismatch$"):
            verify_blueprint(INERT, size=len(INERT), digest="0" * 64)

    def test_unsafe_artifacts(self) -> None:
        """Reject nested path tags, aliases, duplicate keys and invalid HA metadata."""
        for sample in (
            INERT.replace(b"!input note", b"!include ignored.yaml"),
            INERT.replace(b"!input note", b"!secret ignored"),
            INERT.replace(b"!input note", b"!input missing"),
            INERT.replace(b"!input note", b"[" * 50 + b"0" + b"]" * 50),
            INERT.replace(b"synthetic\ntriggers", b"&n synthetic\ntriggers") + b"other: *n\n",
            INERT.replace(b"domain: automation", b"domain: script"),
            INERT + b"actions: []\n",
            INERT + b"---\nother: second document\n",
        ):
            with self.subTest(sample=sample[-40:]), self.assertRaisesRegex(ArtifactError, "^unsafe_artifact$"):
                verify_blueprint(sample, size=len(sample), digest=sha256(sample).hexdigest())


class BlueprintVersionTests(unittest.TestCase):
    """Read the description version that official import keeps."""

    def test_description_line(self) -> None:
        """Accept one version line, including the quoted form HA writes back."""
        authored = (
            "blueprint:\n"
            "  description: >-\n"
            "    Does a thing. Minimum version: 2025.4.0 is prose.\n"
            "\n"
            "    version: 1.2.3\n"
            "  domain: automation\n"
        )
        dumped = 'blueprint:\n  description: "Does a thing. Minimum version: 2025.4.0 is prose.\\nversion: 1.2.3"\n'
        self.assertEqual(blueprint_hub_version(authored.encode()), "1.2.3")
        self.assertEqual(blueprint_hub_version(dumped.encode()), "1.2.3")

    def test_comment_is_not_a_version(self) -> None:
        """Ignore a header comment, and reject zero or several description lines."""
        comment_only = b"# sonoff_version: 9.9.9\nblueprint:\n  description: No version line.\n"
        self.assertIsNone(blueprint_hub_version(comment_only))
        several = b'blueprint:\n  description: "version: 1.0.0\\nversion: 2.0.0\\n"\n'
        self.assertIsNone(blueprint_hub_version(several))


if __name__ == "__main__":
    unittest.main(verbosity=2)
