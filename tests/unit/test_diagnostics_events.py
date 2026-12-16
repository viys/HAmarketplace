"""Keep diagnostic events bounded and free of unrecognized input."""

import json
import logging
import unittest

from custom_components.sonoff_device_hub.runtime.events import EVENT_BYTES, EVENT_LIMIT, EventLog


class DiagnosticEventsTests(unittest.TestCase):
    def test_events_redact_unknown_values_and_cap_exports(self):
        """Keep unsupported values out of logs and bound the exported history."""
        marker = "PRIVATE_TEST_VALUE"
        events = EventLog()
        with self.assertLogs("custom_components.sonoff_device_hub", logging.WARNING) as captured:
            for _ in range(EVENT_LIMIT + 3):
                events.record("refresh_failure", error=marker, counts={"unknown_count": 1, marker: 99})
            events.record(marker, error=marker)

        snapshot = events.snapshot()
        self.assertEqual((len(snapshot), events.dropped), (EVENT_LIMIT, 3))
        exported = json.dumps(snapshot, separators=(",", ":"), ensure_ascii=False)
        self.assertLessEqual(len(exported.encode("utf-8")), EVENT_BYTES)
        self.assertNotIn(marker, str(captured.output) + exported)
