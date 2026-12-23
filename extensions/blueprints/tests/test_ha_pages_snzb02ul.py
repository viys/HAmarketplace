"""Simulate SNZB-02UL custom page snapshots and retained MQTT layouts."""

import json
from pathlib import Path
import unittest

from tools.blueprints.blueprint_runner import BlueprintRunner, HandledServiceError, ScriptStop


BLUEPRINT = Path(__file__).resolve().parents[1] / "automation/sonoff/ha_pages_snzb02ul.yaml"
TOPIC = "z2m/display"
LAYOUT = "snzb02ul_blueprints/display/layout"


class PageTests(unittest.TestCase):
    """Check page updates and recovery without a real MQTT broker."""

    def setUp(self):
        """Start with one Fahrenheit source and seven empty slots."""
        self.runner = BlueprintRunner(BLUEPRINT, dict(target_device="display", slot_1="sensor.temp",
                                                      z2m_topic=TOPIC))
        run = self.runner
        run.devices["display"] = {"identifiers": [("mqtt", "display")]}
        run.set_state("sensor.temp", 68, "°F", device_class="temperature")

    def test_zha_rejoin(self):
        """Only a matching rejoin schedules the delayed eight-slot ZHA snapshot."""
        run = self.runner
        run.devices["display"]["identifiers"] = [("zha", "00:11")]
        start = run.clock
        run.fire("zha_rejoin", device_ieee="00:22")
        self.assertEqual(run.calls, [])
        run.fire("zha_rejoin", device_ieee="00:11")
        self.assertEqual((run.clock - start).total_seconds(), 2)
        [call] = run.calls
        self.assertEqual(call["action"], "zha.set_zigbee_cluster_attribute")
        data = call["data"]
        self.assertEqual((data["ieee"], data["cluster_id"], data["attribute"]), ("00:11", 0xFC11, 0xFFF5))
        self.assertTrue(data["value"].startswith("ha-page-v2:"))
        slots = json.loads(data["value"][11:])
        self.assertEqual([s["id"] for s in slots], list(range(1, 9)))
        self.assertEqual((slots[0]["entity"], slots[0]["state"], slots[0]["unit"]), ("sensor.temp", "68", "°F"))
        self.assertTrue(all(not s["entity"] for s in slots[1:]))

    def test_mqtt_layout_and_unbind(self):
        """Persist a new binding before sending, then clear it only after unbinding."""
        run = self.runner
        # The Home Assistant start trigger has no explicit id.
        run.fire(None)
        saved, update = run.calls
        history = dict(version=1, target=TOPIC, types={"1": ["remote_temperature_custom_page"]})
        self.assertEqual(json.loads(saved["data"]["payload"]), history)
        self.assertEqual(saved["data"]["topic"], LAYOUT)
        self.assertTrue(saved["data"]["retain"])
        self.assertEqual(saved["data"]["qos"], 1)
        self.assertEqual(update["data"]["topic"], TOPIC + "/set")
        self.assertFalse(update["data"]["retain"])
        self.assertEqual(update["data"]["qos"], 1)
        self.assertEqual(json.loads(update["data"]["payload"]), {
            "remote_temperature_custom_page": {"id": 1, "unit": "celsius", "value": 20},
        })
        run.wait_payload = saved["data"]["payload"]
        run.calls.clear()
        run.fire(None)
        self.assertEqual(run.calls, [update])

        run.inputs["slot_1"] = []
        run.calls.clear()
        run.fire(None)
        clear, saved = run.calls
        self.assertEqual(json.loads(clear["data"]["payload"]),
                         {"remote_temperature_custom_page": {"id": 1, "state": "unbound"}})
        self.assertEqual(saved["data"]["topic"], LAYOUT)
        self.assertEqual(json.loads(saved["data"]["payload"])["types"], {})

    def test_failed_clear_preserves_layout(self):
        """Leave the retained binding available for retry if the unbind fails."""
        run = self.runner
        run.inputs["slot_1"] = []
        run.wait_payload = json.dumps(dict(version=1, target=TOPIC, types={"1": ["remote_battery"]}))
        run.fail.add(TOPIC + "/set")
        with self.assertRaises(HandledServiceError):
            run.fire(None)
        [clear] = run.calls
        self.assertEqual(clear["data"]["topic"], TOPIC + "/set")
        self.assertEqual(json.loads(clear["data"]["payload"]), {"remote_battery": {"id": 1, "state": "unbound"}})

    def test_mqtt_batch(self):
        """Keep columns together and delay only between the two write packets."""
        run = self.runner
        for index in range(2, 9):
            run.inputs[f"slot_{index}"] = "sensor.temp"
        start = run.clock
        run.fire(None)
        self.assertEqual((run.clock - start).total_seconds(), 0.3)
        saved, first, last = run.calls
        self.assertTrue(saved["data"]["retain"])
        for index, call in enumerate((first, last)):
            self.assertEqual(call["data"]["topic"], TOPIC + "/set")
            packet = json.loads(call["data"]["payload"])["write"]["payload"]["remoteSensorData"]["elements"]
            self.assertEqual(packet[:6], [1, 2, index, 3, 29, 4])
            self.assertEqual(packet[7::7], [1 + index * 4, 3 + index * 4, 2 + index * 4, 4 + index * 4])
            self.assertLessEqual(len(packet) + 6, 50)

    def test_invalid_history(self):
        """An existing automation must not overwrite missing, oversized or foreign history."""
        run = self.runner
        run.env.globals["this"] = {"attributes": {"last_triggered": run.clock}}
        for payload in (None, "x" * 8193, "{", json.dumps(dict(version=1, target="other", types={}))):
            run.wait_payload = payload
            run.fire(None)
            self.assertIsInstance(run.last_stop, ScriptStop)
            self.assertTrue(run.last_stop.args[1])
            self.assertEqual(run.calls, [])

    def test_invalid_target(self):
        """Block ambiguous backends, unsafe topics and sources on the target itself."""
        run = self.runner
        run.devices["display"]["identifiers"].append(("zha", "00:11"))
        run.fire(None)
        self.assertIsInstance(run.last_stop, ScriptStop)
        self.assertTrue(run.last_stop.args[1])
        run.devices["display"]["identifiers"].pop()
        run.inputs["z2m_topic"] = "z2m/+"
        run.fire(None)
        self.assertIsInstance(run.last_stop, ScriptStop)
        self.assertTrue(run.last_stop.args[1])
        run.inputs["z2m_topic"] = TOPIC
        run.entity_map["display"] = ["sensor.temp"]
        run.fire(None)
        self.assertIsInstance(run.last_stop, ScriptStop)
        self.assertTrue(run.last_stop.args[1])
        self.assertEqual(run.calls, [])
