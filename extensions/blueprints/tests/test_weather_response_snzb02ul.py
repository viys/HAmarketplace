"""Test SNZB-02UL weather requests and periodic MQTT updates."""

import json
from pathlib import Path
import unittest

from tools.blueprints.blueprint_runner import BlueprintRunner, ScriptStop


BLUEPRINT = Path(__file__).resolve().parents[1] / "automation/sonoff/weather_response_snzb02ul.yaml"


class WeatherTests(unittest.TestCase):
    """Check backend selection and all six device weather categories."""

    def setUp(self):
        """Provide a weather entity and one target with a stable IEEE address."""
        self.run_weather = BlueprintRunner(BLUEPRINT, dict(target_device="display",
            weather_entity="weather.home", z2m_topic="z2m/display"))
        self.run_weather.devices["display"] = {"identifiers": [("zha", "00:11")]}

    def test_matching_request_only(self):
        """Ignore other devices and unsolicited updates before answering a ZHA request."""
        run = self.run_weather
        run.set_state("weather.home", "sunny")
        run.fire("zha_request", device_ieee="00:22")
        run.fire("weather_changed")
        self.assertEqual(run.calls, [])
        for code, state in enumerate(("clear-night", "partlycloudy", "fog", "pouring", "snowy", "windy")):
            run.set_state("weather.home", state)
            run.fire("zha_request", device_ieee="00:11")
            [call] = run.calls
            self.assertEqual(call["action"], "zha.issue_zigbee_cluster_command")
            data = call["data"]
            self.assertEqual((data["ieee"], data["cluster_id"], data["command"]), ("00:11", 0xFC11, 0x14))
            self.assertEqual(data["params"], {"device_type": 0, "length": 1, "weather": code})
            run.calls.clear()

    def test_mqtt_refresh(self):
        """Publish native weather names with QoS 1 and reject command topics."""
        run = self.run_weather
        run.devices["display"]["identifiers"] = [("mqtt", "display")]
        run.set_state("weather.home", "lightning-rainy")
        run.fire("zha_request", device_ieee="00:11")
        run.fire("refresh")
        [call] = run.calls
        self.assertEqual(call["action"], "mqtt.publish")
        self.assertEqual(json.loads(call["data"]["payload"]), {"weather": "rain"})
        self.assertEqual(call["data"]["topic"], "z2m/display/set")
        self.assertEqual(call["data"]["qos"], 1)
        self.assertFalse(call["data"]["retain"])
        run.inputs["z2m_topic"] = "z2m/display/set"
        run.fire("ha_started")
        self.assertIsInstance(run.last_stop, ScriptStop)
        self.assertTrue(run.last_stop.args[1])
        self.assertEqual(len(run.calls), 1)

    def test_no_fallback_weather(self):
        """Skip missing or unmapped states and block manual runs on ambiguous targets."""
        run = self.run_weather
        for state in ("unavailable", "unmapped"):
            run.set_state("weather.home", state)
            run.fire("zha_request", device_ieee="00:11")
            self.assertIsInstance(run.last_stop, ScriptStop)
            self.assertFalse(run.last_stop.args[1])
        run.devices["display"]["identifiers"].append(("mqtt", "display"))
        run.fire("refresh")
        with self.assertRaises(ScriptStop) as stop:
            run.execute(run.doc["actions"], run.last_scope)
        self.assertTrue(stop.exception.args[1])
        self.assertEqual(run.calls, [])
