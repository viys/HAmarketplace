"""Check the Hub ZIP allowlist without requiring a frontend build."""

import unittest

from tools.package.package_marketplace import COMPONENT, RUNTIME_FILES


class HubPackageTests(unittest.TestCase):
    """Keep the explicit package contents in sync with the integration."""

    def test_package_includes_all_python_modules(self):
        """Report both missing modules and stale paths relative to the ZIP root."""
        modules = {
            path.relative_to(COMPONENT).as_posix()
            for path in COMPONENT.rglob("*.py") if path.is_file()
        }
        listed = {name for name in RUNTIME_FILES if name.endswith(".py")}
        self.assertSetEqual(modules, listed)

    def test_package_paths_are_unique(self):
        """Catch duplicate entries before the packager converts paths to a dict."""
        self.assertCountEqual(RUNTIME_FILES, set(RUNTIME_FILES))

    def test_package_includes_all_translation_files(self):
        """Ship every translations JSON file that Home Assistant can load."""
        translations = {
            path.relative_to(COMPONENT).as_posix()
            for path in (COMPONENT / "translations").glob("*.json") if path.is_file()
        }
        listed = {name for name in RUNTIME_FILES if name.startswith("translations/")}
        self.assertSetEqual(translations, listed)

    def test_package_lists_the_bundled_extensions_archive(self):
        """Hub packaging must ship the extensions archive that runtime loads."""
        self.assertIn("bundled/extensions.zip", RUNTIME_FILES)
