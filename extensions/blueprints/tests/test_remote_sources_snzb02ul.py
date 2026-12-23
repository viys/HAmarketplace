"""Exercise SNZB-02UL homepage sensor forwarding."""

import json
from pathlib import Path
import unittest

from tools.blueprints.blueprint_runner import BlueprintRunner, ScriptStop


BLUEPRINT = Path(__file__).resolve().parents[1] / "automation/sonoff/remote_sources_snzb02ul.yaml"
CONTROL = "switch.display_remote_sensor_source"
UNIT = "select.display_remote_pressure_unit"


class RemoteSourceTests(unittest.TestCase):
    """Check discovery, unit conversion, source admission and independent writes."""

    def setUp(self):
        """Populate three readings and the target's remote sensor switch."""
        self.runner = BlueprintRunner(BLUEPRINT, dict(
            target_device="display", source_temperature="sensor.temp", source_humidity="sensor.rh",
            source_pressure="sensor.pressure", z2m_topic="z2m/display",
        ))
        run = self.runner
        run.devices["display"] = {"identifiers": [("zha", "00:11")]}
        run.entity_map["display"] = [CONTROL]
        run.set_state(CONTROL, "on")
        run.set_state("sensor.temp", 68, "°F")
        run.set_state("sensor.rh", 45.5, "%")
        run.set_state("sensor.pressure", 1013.25, "hPa")

    def test_independent_zha_writes(self):
        """A failed temperature write must not prevent humidity and pressure updates."""
        run = self.runner
        run.fail.add(0xFFF1)
        run.fire("ha_started")
        self.assertEqual(len(run.errors), 1)
        self.assertEqual([(c["data"]["attribute"], c["data"]["value"]) for c in run.calls],
                         [(0xFFF1, 2000), (0xFFF2, 4550), (0xFFF3, 101325)])
        for call in run.calls:
            self.assertEqual(call["action"], "zha.set_zigbee_cluster_attribute")
            self.assertEqual(call["data"]["cluster_id"], 0xFC11)
        run.calls.clear()
        run.fail.clear()
        old = run.states["sensor.temp"]
        new = run.set_state("sensor.temp", 268.15, "K")
        run.fire("source_changed", "sensor.temp", old, new)
        [call] = run.calls
        self.assertEqual(call["data"]["value"], -500)

    def test_filtered_events_and_feedback(self):
        """Drop unrelated events, unchanged values, invalid readings and feedback loops."""
        run = self.runner
        run.fire("mqtt_refresh")
        run.fire("source_changed", "sensor.other")
        old = run.states["sensor.temp"]
        run.fire("source_changed", "sensor.temp", old, old)
        run.set_state("sensor.temp", "unavailable")
        run.set_state("sensor.rh", 101, "%")
        run.set_state("sensor.pressure", -1, "hPa")
        run.fire("ha_started")
        run.entity_map["display"].append("sensor.temp")
        run.fire("ha_started")
        with self.assertRaises(ScriptStop):
            run.execute(run.doc["actions"], run.last_scope)
        run.devices["display"]["identifiers"] = []
        run.fire("ha_started")
        with self.assertRaises(ScriptStop):
            run.execute(run.doc["actions"], run.last_scope)
        self.assertEqual(run.calls, [])

    def test_mqtt_refresh_and_pressure_units(self):
        """Check legacy hPa and the newer converter's scaled pressure input."""
        run = self.runner
        run.devices["display"]["identifiers"] = [("mqtt", "display")]
        run.set_state(CONTROL, "disable")
        run.fire("mqtt_refresh")
        self.assertEqual(run.calls, [])
        run.set_state(CONTROL, "enable")
        for unit, pressure in ((None, 1013.25), ("hPa", 101.32), ("mmHg", 75.99)):
            if unit:
                run.entity_map["display"] = [CONTROL, UNIT]
                run.set_state(UNIT, unit)
            run.fire("mqtt_refresh")
            self.assertEqual([json.loads(c["data"]["payload"]) for c in run.calls], [
                {"remote_temperature": 20}, {"remote_humidity": 45.5}, {"remote_pressure": pressure},
            ])
            for call in run.calls:
                self.assertEqual(call["action"], "mqtt.publish")
                self.assertEqual(call["data"]["topic"], "z2m/display/set")
                self.assertFalse(call["data"]["retain"])
            run.calls.clear()
        run.inputs["z2m_topic"] = "z2m/#"
        run.fire("mqtt_refresh")
        self.assertIsInstance(run.last_stop, ScriptStop)
        self.assertTrue(run.last_stop.args[1])
        self.assertEqual(run.calls, [])
