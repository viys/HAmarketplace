"""Cover quirks directory creation and configuration.yaml path injection."""

from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from homeassistant.components.zha.const import CONF_CUSTOM_QUIRKS_PATH

from custom_components.sonoff_device_hub.quirks.quirk_config import (
    ensure_quirks_directory,
    ensure_zha_custom_quirks_path,
    _patch_configuration_yaml,
)
from custom_components.sonoff_device_hub.quirks.quirk_preflight import QuirkPreflightError, configured_directory, quirk_directory_path


class QuirkConfigTests(unittest.TestCase):
    """Safe mkdir and YAML merge for ZHA custom_quirks_path."""

    def test_create_missing_directory(self):
        """Create a missing absolute quirks directory and reject symlinks."""
        with TemporaryDirectory() as scratch:
            root = Path(scratch)
            missing = root / "nested" / "zha_quirks"
            self.assertFalse(missing.exists())
            created = ensure_quirks_directory(missing)
            self.assertTrue(created.is_dir())
            self.assertEqual(created, configured_directory(str(missing)))

            target = root / "real"
            target.mkdir()
            redirect = root / "link"
            redirect.symlink_to(target, target_is_directory=True)
            with self.assertRaisesRegex(QuirkPreflightError, "^quirks_not_configured$"):
                ensure_quirks_directory(redirect)
            with self.assertRaisesRegex(QuirkPreflightError, "^quirks_not_configured$"):
                quirk_directory_path(str(redirect))

    def test_bind_allows_missing_path_shape(self):
        """Allow binding to a missing absolute path; configured_directory still requires it."""
        with TemporaryDirectory() as scratch:
            missing = Path(scratch) / "later"
            self.assertEqual(quirk_directory_path(str(missing)), missing)
            with self.assertRaisesRegex(QuirkPreflightError, "^quirks_not_configured$"):
                configured_directory(str(missing))

    def test_patch_yaml_adds_path_without_overwrite(self):
        """Insert custom_quirks_path when absent and leave an existing value alone."""
        with TemporaryDirectory() as scratch:
            config = Path(scratch) / "configuration.yaml"
            quirks = Path(scratch) / "zha_quirks"
            quirks.mkdir()
            config.write_text("default_config:\n\nzha:\n  enable_quirks: true\n", encoding="utf-8")
            self.assertTrue(_patch_configuration_yaml(config, str(quirks)))
            text = config.read_text(encoding="utf-8")
            self.assertIn(CONF_CUSTOM_QUIRKS_PATH, text)
            self.assertIn(str(quirks), text)
            self.assertFalse(_patch_configuration_yaml(config, str(quirks)))

            other = Path(scratch) / "other_quirks"
            other.mkdir()
            # Existing key must not be overwritten with a different path.
            self.assertFalse(_patch_configuration_yaml(config, str(other)))
            self.assertIn(str(quirks), config.read_text(encoding="utf-8"))
            self.assertNotIn(str(other), config.read_text(encoding="utf-8"))

    def test_patch_yaml_rejects_include_shape(self):
        """Refuse non-mapping zha values that cannot be merged safely."""
        with TemporaryDirectory() as scratch:
            config = Path(scratch) / "configuration.yaml"
            quirks = Path(scratch) / "zha_quirks"
            quirks.mkdir()
            config.write_text("zha: !include zha.yaml\n", encoding="utf-8")
            with self.assertRaisesRegex(QuirkPreflightError, "^quirks_config_unavailable$"):
                _patch_configuration_yaml(config, str(quirks))

    def test_ensure_uses_runtime_path_when_configured(self):
        """When ZHA already exposes a path, only ensure that directory."""
        with TemporaryDirectory() as scratch:
            quirks = Path(scratch) / "configured"
            config = Path(scratch) / "configuration.yaml"
            config.write_text("default_config:\n", encoding="utf-8")
            hass = SimpleNamespace(
                data={"zha": SimpleNamespace(yaml_config={CONF_CUSTOM_QUIRKS_PATH: str(quirks)})},
                config=SimpleNamespace(path=lambda name: str(Path(scratch) / name)),
            )
            # DATA_ZHA key is the real constant — patch lookup via hass.data.get path in ensure.
            from homeassistant.components.zha.const import DATA_ZHA
            hass.data = {DATA_ZHA: SimpleNamespace(yaml_config={CONF_CUSTOM_QUIRKS_PATH: str(quirks)})}
            result = ensure_zha_custom_quirks_path(hass)
            self.assertFalse(result.wrote_yaml)
            self.assertFalse(result.restart_required)
            self.assertTrue(Path(result.path).is_dir())
            self.assertEqual(Path(result.path), quirks)

    def test_ensure_writes_yaml_when_unconfigured(self):
        """Create default directory and write configuration.yaml when ZHA has no path."""
        with TemporaryDirectory() as scratch:
            config = Path(scratch) / "configuration.yaml"
            config.write_text("default_config:\n", encoding="utf-8")
            from homeassistant.components.zha.const import DATA_ZHA
            hass = SimpleNamespace(
                data={DATA_ZHA: SimpleNamespace(yaml_config={})},
                config=SimpleNamespace(path=lambda name: str(Path(scratch) / name)),
            )
            result = ensure_zha_custom_quirks_path(hass)
            self.assertTrue(result.wrote_yaml)
            self.assertTrue(result.restart_required)
            self.assertTrue(Path(result.path).is_dir())
            self.assertIn(CONF_CUSTOM_QUIRKS_PATH, config.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
