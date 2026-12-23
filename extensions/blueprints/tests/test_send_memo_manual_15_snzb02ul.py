"""Exercise manual SNZB-02UL note writes with the offline blueprint runner."""

import json
from pathlib import Path
import unittest

from tools.blueprints.blueprint_runner import BlueprintRunner, ScriptStop


BLUEPRINT = Path(__file__).resolve().parents[1] / "automation/sonoff/send_memo_manual_15_snzb02ul.yaml"


class MemoTests(unittest.TestCase):
    """Check the manual action boundary between HA and the ZHA quirk."""

    def test_write_and_clear(self):
        """Preserve manual line breaks, quotes and alignment, including an empty note."""
        for text, alignment in (('A "note"\r\n\n123456789012345', "1"), ("", "0")):
            run = BlueprintRunner(BLUEPRINT, dict(target_device="display", ascii_text=text,
                                                  text_alignment=alignment))
            self.assertEqual(run.doc["triggers"], [])
            scope = dict(device_attr=lambda device, key: [("zha", "00:11")])
            run.variables(run.doc["variables"], scope)
            run.execute(run.doc["actions"], scope)
            [call] = run.calls
            self.assertEqual(call["action"], "zha.set_zigbee_cluster_attribute")
            data = call["data"]
            self.assertEqual((data["ieee"], data["endpoint_id"], data["cluster_id"], data["attribute"]),
                             ("00:11", 1, 0xFC11, 0x2030))
            self.assertTrue(data["value"].startswith("memo:"))
            self.assertEqual(json.loads(data["value"][5:]), {"text": text, "alignment": int(alignment)})

    def test_invalid_manual_inputs(self):
        """Reject missing IEEE addresses and unsupported alignment before writing."""
        for backend, alignment in (("mqtt", "0"), ("zha", "2")):
            run = BlueprintRunner(BLUEPRINT, dict(target_device="display", text_alignment=alignment))
            scope = dict(device_attr=lambda device, key: [(backend, "00:11")])
            run.variables(run.doc["variables"], scope)
            with self.assertRaises(ScriptStop) as stop:
                run.execute(run.doc["actions"], scope)
            self.assertTrue(stop.exception.args[1])
            self.assertEqual(run.calls, [])
