"""Test-only handling of Catalog CLI diagnostics."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
import sys
from unittest import TestCase


FIXTURE_ROOT = Path(__file__).resolve().parents[3] / "tests/fixtures/catalog"


class CatalogTestCase(TestCase):
    """Keep repeated diagnostics readable without changing production logging."""

    _reported_warnings = set()

    def setUp(self):
        """Replay each distinct warning once across repeated catalog builds."""
        # Register replay first so stderr is restored even after a failing setup.
        self.diagnostics = StringIO()
        self.expected_lines = set()
        self.addCleanup(self._replay_diagnostics)
        self.enterContext(redirect_stderr(self.diagnostics))
        self.enterContext(redirect_stdout(StringIO()))

    def assert_diagnostic(self, line):
        """Consume an expected diagnostic from a simulated failure."""
        # A missing warning should fail the test that exercises that fallback.
        self.assertIn(line, self.diagnostics.getvalue().splitlines())
        self.expected_lines.add(line)

    def _replay_diagnostics(self):
        """Forward unexpected output and retain the first copy of each warning."""
        for line in self.diagnostics.getvalue().splitlines():
            if line in self.expected_lines:
                continue
            # Only deduplicate identical warnings, never errors or tracebacks.
            if line.startswith("WARNING: "):
                if line in self._reported_warnings:
                    continue
                self._reported_warnings.add(line)
            print(line, file=sys.stderr)

    def assert_cli_error(self, expected, command, *args):
        """Require the intended rejection and show the complete log on failure."""
        # A generic nonzero exit also covers unrelated input and fixture errors.
        with redirect_stderr(StringIO()) as log:
            status = command(*args)
        output = log.getvalue()
        errors = [line for line in output.splitlines() if line.startswith("ERROR: ")]
        self.assertEqual(status, 1, output)
        self.assertEqual(errors, [f"ERROR: {expected}"], output)
