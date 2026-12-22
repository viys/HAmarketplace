"""Repository-wide blueprint, runner, and coverage tests."""

from contextlib import redirect_stdout
from dataclasses import dataclass
from datetime import datetime, timezone
import io
import json
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch

from jinja2 import Environment
import yaml

from tools.blueprints.blueprint_coverage import Recorder
from tools.blueprints.blueprint_runner import (
    BlueprintRunner, HandledServiceError, ScriptStop, ha_bool, is_number,
)
from tools.blueprints.run_coverage import (
    changed_lines, evaluate_gates, load_thresholds, main, metric, write_reports,
)


ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class InputReference:
    """Keep !input references distinct from ordinary YAML strings."""

    name: str


class BlueprintLoader(yaml.SafeLoader):
    """Load HA input tags and reject silently overwritten YAML mapping keys."""

    def construct_mapping(self, node, deep=False):
        """Reject duplicate keys with a useful YAML source location."""
        # SafeLoader would otherwise keep only the last occurrence of a key.
        keys = set()
        for key_node, _ in node.value:
            key = self.construct_object(key_node, deep=deep)
            if key in keys:
                raise yaml.constructor.ConstructorError(
                    "while reading a blueprint", node.start_mark,
                    f"duplicate key: {key}", key_node.start_mark,
                )
            keys.add(key)
        return super().construct_mapping(node, deep=deep)


def input_reference(loader, node):
    """Preserve each input name for declaration checks."""
    # Register on this loader only; unrelated YAML readers stay unchanged.
    return InputReference(loader.construct_scalar(node))


BlueprintLoader.add_constructor("!input", input_reference)


def walk(value):
    """Visit nested YAML values for input-reference and template checks."""
    # Include containers so callers can inspect values without reparsing YAML.
    yield value
    if isinstance(value, dict):
        for child in value.values():
            yield from walk(child)
    elif isinstance(value, list):
        for child in value:
            yield from walk(child)


class BlueprintTests(unittest.TestCase):
    """Catch malformed YAML, broken inputs, and invalid templates."""

    @classmethod
    def setUpClass(cls):
        """Load every automation blueprint, failing if discovery finds none."""
        # Future vendor directories are automatically included.
        paths = sorted((ROOT / "automation").rglob("*.yaml"))
        if not paths:
            raise AssertionError("No automation blueprints discovered")
        cls.documents = {
            path: yaml.load(path.read_text(encoding="utf-8"), Loader=BlueprintLoader)
            for path in paths
        }

    def test_blueprint_structure(self):
        """Require automation metadata, an explicit trigger list and at least one action."""
        # This checks repository contracts, not the complete Home Assistant schema.
        for path, document in self.documents.items():
            with self.subTest(blueprint=path.name):
                self.assertIsInstance(document, dict)
                blueprint = document["blueprint"]
                for field in ("name", "author", "description"):
                    self.assertIn(field, blueprint)
                    self.assertIsInstance(blueprint[field], str)
                    self.assertTrue(blueprint[field].strip())
                versions = re.findall(
                    r"(?m)^[ \t]*version:[ \t]*['\"]?(\d+\.\d+\.\d+)['\"]?[ \t]*$",
                    blueprint["description"],
                )
                self.assertEqual(len(versions), 1)
                self.assertEqual(blueprint["domain"], "automation")
                self.assertIsInstance(blueprint["input"], dict)
                for field in ("triggers", "actions"):
                    self.assertIn(field, document)
                    self.assertIsInstance(document[field], list)
                # Manual automations explicitly declare triggers: [] and run actions on demand.
                self.assertTrue(document["actions"])
                self.assertIn(document.get("mode", "single"),
                              ("single", "restart", "queued", "parallel"))
                minimum = blueprint.get("homeassistant", {}).get("min_version")
                if minimum is not None:
                    self.assertRegex(str(minimum), r"^\d{4}\.\d{1,2}\.\d+$")

    def test_model_id_selectors_require_home_assistant_2025_4(self):
        """Reject minimum versions older than the model_id selector feature."""
        # HA Core 2025.4.0 added model_id to DEVICE_FILTER_SELECTOR_CONFIG_SCHEMA.
        for path, document in self.documents.items():
            blueprint = document["blueprint"]
            if not any(isinstance(item, dict) and "model_id" in item
                       for item in walk(blueprint["input"])):
                continue
            with self.subTest(blueprint=path.name):
                minimum = blueprint.get("homeassistant", {}).get("min_version")
                self.assertIsNotNone(minimum, "model_id requires an explicit minimum HA version")
                self.assertGreaterEqual(tuple(map(int, str(minimum).split("."))), (2025, 4, 0))

    def test_each_blueprint_has_one_dedicated_test_file(self):
        """Require matching test names and catch stale or extra test modules."""
        expected = {f"test_{path.stem}.py" for path in self.documents}
        self.assertEqual(len(expected), len(self.documents), "Blueprint stems must be unique")
        # Shared tests have their own directory; all other tests must match blueprints.
        tests = ROOT / "tests"
        actual = {path.relative_to(tests).as_posix() for path in tests.rglob("test_*.py")
                  if not path.is_relative_to(tests / "common")}
        self.assertEqual(actual, expected)

    def test_input_references_are_declared(self):
        """Catch misspelled or removed inputs used anywhere in a blueprint."""
        # Input section groups may contain nested input declarations.
        for path, document in self.documents.items():
            declared = set(document["blueprint"]["input"])
            for item in walk(document["blueprint"]["input"]):
                if isinstance(item, dict) and isinstance(item.get("input"), dict):
                    declared.update(item["input"])
            for item in walk(document):
                if isinstance(item, InputReference):
                    with self.subTest(blueprint=path.name, input=item.name):
                        self.assertIn(item.name, declared)

    def test_template_syntax(self):
        """Parse every Jinja template without pretending to provide HA runtime state."""
        # Parsing catches syntax errors while allowing HA-specific functions/filters.
        environment = Environment()
        for path, document in self.documents.items():
            for value in walk(document):
                if isinstance(value, str) and any(tag in value for tag in ("{{", "{%", "{#")):
                    with self.subTest(blueprint=path.name, template=value[:100]):
                        environment.parse(value)

    def test_duplicate_yaml_keys_are_rejected(self):
        """Ensure malformed mappings cannot produce a misleading passing check."""
        # A duplicate top-level key must fail instead of hiding earlier definitions.
        with self.assertRaises(yaml.constructor.ConstructorError):
            yaml.load("mode: queued\nmode: parallel\n", Loader=BlueprintLoader)


class RunnerSemanticsTests(unittest.TestCase):
    """Prevent fixture coercions from fabricating firmware routing or valid readings."""

    def runner(self, source, inputs=None):
        """Load a temporary automation so execute() can record coverage hits."""
        # Common tests must not depend on a product Blueprint being present.
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (root / "automation").mkdir()
        path = root / "automation" / "example.yaml"
        path.write_text(source, encoding="utf-8")
        self.enterContext(patch("tools.blueprints.blueprint_runner.RECORDER", Recorder(root)))
        return BlueprintRunner(path, inputs or {})

    def test_render_preserves_hex_scientific_and_quoted_strings(self):
        """Do not turn firmware version strings into integers before YAML validation."""
        # HA's result parser accepts simple decimals, unlike NativeEnvironment's literals.
        blueprint = Path(self.enterContext(tempfile.TemporaryDirectory())) / "example.yaml"
        blueprint.write_text(SOURCE, encoding="utf-8")
        with patch("tools.blueprints.blueprint_runner.RECORDER", Recorder(blueprint.parent)):
            run = BlueprintRunner(blueprint, {})
        for value in ("0x00001006", "1e3", "1_000", "'quoted'", "1+2j"):
            self.assertEqual(run.render("{{ value }}", {"value": value}), value)
        for value, expected in (("20", 20), ("-5.5", -5.5), ("True", True),
                                ("False", False), ("[1, 2]", [1, 2]), ("{'a': 1}", {"a": 1})):
            self.assertEqual(run.render("{{ value }}", {"value": value}), expected)

    def test_boolean_filter_handles_lowercase_false(self):
        """Legacy firmware fallback outputs lowercase false and must stay false."""
        # A plain Python bool('false') would incorrectly enable the newer-firmware branch.
        for value in ("false", "False", "off", "0", False):
            self.assertFalse(ha_bool(value))
        for value in ("true", "True", "on", "1", True):
            self.assertTrue(ha_bool(value))

    def test_numeric_validation_rejects_nonfinite_values(self):
        """Match the numeric validity distinction used in real source guards."""
        # Unknown, infinity, and NaN must never pass only because float() accepts some.
        for value in ("unknown", "unavailable", "NaN", "inf", "-inf", None, "--1"):
            self.assertFalse(is_number(value))
        for value in ("-5", "20.5", 0, 20):
            self.assertTrue(is_number(value))

    def test_omitted_section_inputs_use_nested_defaults(self):
        """Resolve grouped selector defaults when the caller omits those inputs."""
        # HA keeps sectioned fields in the same input namespace as top-level inputs.
        run = self.runner(SECTIONED_SOURCE, {"target_device": "dev"})
        self.assertEqual(run.render(("input", "slot_1"), {}), [])
        self.assertEqual(run.render(("input", "type_1"), {}), "auto")
        self.assertEqual(run.render(("input", "target_device"), {}), "dev")

    def test_json_filters_keep_mqtt_payloads_as_text(self):
        """Keep to_json output as a string and decode from_json objects."""
        # literal_eval would otherwise turn a JSON object payload back into a dict.
        run = self.runner(SOURCE)
        payload = run.render("{{ {'weather': ['sunny']} | to_json }}", {})
        self.assertIsInstance(payload, str)
        self.assertEqual(json.loads(payload), {"weather": ["sunny"]})
        self.assertEqual(run.render("{{ '{\"version\": 1}' | from_json }}", {}), {"version": 1})
        self.assertEqual(run.render("{{ 'bad' | from_json({'version': -1}) }}", {}), {"version": -1})

    def test_if_stop_and_delay_follow_script_order(self):
        """Honor if/else, abort on stop, and advance the fake clock for delay."""
        # A stop inside then must skip later top-level actions.
        run = self.runner(CONTROL_SOURCE)
        scope = {"allow": True, "states": run.states}
        run.execute(run.doc["actions"], scope)
        self.assertEqual([call["data"]["value"] for call in run.calls], [1, 2])
        self.assertEqual(run.clock, datetime(2026, 1, 1, 0, 0, 2, 300000, tzinfo=timezone.utc))

        blocked = self.runner(CONTROL_SOURCE)
        blocked.fire("manual")
        self.assertEqual(blocked.calls, [])
        self.assertIsInstance(blocked.last_stop, ScriptStop)
        self.assertEqual(blocked.last_stop.args[0], "blocked")

    def test_wait_for_trigger_uses_retained_payload_or_timeout(self):
        """Model one MQTT wait without sleeping or contacting a broker."""
        # Tests inject wait_payload; a missing payload is a timeout.
        run = self.runner(WAIT_SOURCE)
        run.wait_payload = "retained"
        run.fire("manual")
        self.assertEqual(run.calls[0]["data"]["payload"], "retained")

        timed_out = self.runner(WAIT_SOURCE)
        timed_out.fire("manual")
        self.assertEqual(timed_out.calls, [])

    def test_repeat_exposes_last_and_mqtt_failures_use_topic(self):
        """Keep repeat.last accurate and inject mqtt.publish errors by topic."""
        # Existing attribute/entity failure keys must keep working for other services.
        run = self.runner(REPEAT_SOURCE)
        run.fire("manual")
        self.assertEqual([call["data"]["payload"] for call in run.calls], ["one", "two"])
        self.assertEqual(run.calls[-1]["data"]["topic"], "device/set")

        failed = self.runner(REPEAT_SOURCE)
        failed.fail.add("device/set")
        with self.assertRaises(HandledServiceError):
            failed.fire("manual")

    def test_event_fire_passes_extra_trigger_data(self):
        """Expose extra event fields used by device request triggers."""
        # Weather and rejoin automations match on payload fields beyond entity_id.
        run = self.runner(EVENT_SOURCE)
        run.fire("request", device_ieee="00:11")
        self.assertEqual(run.calls[0]["data"]["ieee"], "00:11")


SOURCE = """blueprint:
  name: Example
conditions:
  - condition: template
    value_template: '{{ allowed }}'
actions:
  - choose:
      - conditions:
          - condition: template
            value_template: '{{ ready }}'
        sequence:
          - action: number.set_value
            data:
              value: 10
"""

SECTIONED_SOURCE = """blueprint:
  name: Sectioned
  input:
    target_device:
      default: missing
    column_1:
      input:
        slot_1:
          default: []
        type_1:
          default: auto
triggers: []
actions:
  - action: number.set_value
    data:
      value: 1
"""

CONTROL_SOURCE = """blueprint:
  name: Control
variables:
  allow: false
triggers:
  - trigger: event
    id: manual
    event_type: test
actions:
  - if:
      condition: template
      value_template: '{{ allow }}'
    then:
      - delay: "00:00:02"
      - delay:
          milliseconds: 300
      - action: number.set_value
        data:
          value: 1
    else:
      - stop: blocked
        error: true
      - action: number.set_value
        data:
          value: 99
  - action: number.set_value
    data:
      value: 2
"""

WAIT_SOURCE = """blueprint:
  name: Wait
triggers:
  - trigger: event
    id: manual
    event_type: test
actions:
  - wait_for_trigger:
      - trigger: mqtt
        topic: layout
    continue_on_timeout: false
  - action: mqtt.publish
    data:
      topic: device/set
      payload: '{{ wait.trigger.payload }}'
"""

REPEAT_SOURCE = """blueprint:
  name: Repeat
triggers:
  - trigger: event
    id: manual
    event_type: test
actions:
  - repeat:
      for_each: [one, two]
      sequence:
        - action: mqtt.publish
          data:
            topic: device/set
            payload: '{{ repeat.item }}'
        - if:
            - condition: template
              value_template: '{{ not repeat.last }}'
          then:
            - delay:
                milliseconds: 1
"""

EVENT_SOURCE = """blueprint:
  name: Event
triggers:
  - trigger: event
    id: request
    event_type: zha_event
actions:
  - action: zha.issue_zigbee_cluster_command
    data:
      ieee: '{{ trigger.event.data.device_ieee }}'
"""


class CoverageTests(unittest.TestCase):
    """Check that static loading and successful test counts cannot fabricate coverage."""

    def setUp(self):
        """Create a fresh two-blueprint inventory for each recorder test."""
        # An unbound second file must still contribute uncovered opportunities.
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.config = self.root / "thresholds.json"
        self.thresholds = dict(changed_actions=90, changed_branches=80,
                               overall_actions=90, overall_branches=80)
        self.config.write_text(json.dumps(self.thresholds), encoding="utf-8")
        (self.root / "automation").mkdir()
        self.file = self.root / "automation/example.yaml"
        self.file.write_text(SOURCE, encoding="utf-8")
        (self.root / "automation/untested.yaml").write_text(SOURCE, encoding="utf-8")
        self.recorder = Recorder(self.root)
        self.document = yaml.safe_load(SOURCE)
        self.recorder.bind(self.file, self.document)

    def test_loading_records_no_execution(self):
        """Inventory and object binding must leave every point uncovered."""
        # A file merely passing structural validation has zero behavior coverage.
        self.assertEqual(sum(row["hits"] for row in self.recorder.rows()), 0)
        self.assertEqual(len(self.recorder.rows()), 16)
        self.assertEqual(metric([]), "N/A")

    def test_true_false_and_no_match_are_distinct(self):
        """Record only actually evaluated outcomes at their exact source locations."""
        # A true condition does not imply its false or the choose no-match path ran.
        condition = self.document["conditions"][0]
        action = self.document["actions"][0]
        self.recorder.hit(condition, "condition", "true")
        self.recorder.hit(action, "choose", 0)
        self.recorder.hit(action, "action", "reached")
        rows = self.recorder.rows()
        self.assertEqual(sum(row["hits"] > 0 for row in rows), 3)
        self.assertTrue(all(row["hits"] == 0 for row in rows if "untested" in row["file"]))
        self.assertTrue(all(row["hits"] == 0 for row in rows if row["outcome"] in ("false", "none")))
        self.assertEqual(next(row["line"] for row in rows if row["hits"] and row["kind"] == "condition"), 4)

    def test_unknown_execution_point_fails_loudly(self):
        """Do not create an opportunity dynamically when instrumentation is wrong."""
        # Fabricated branch labels must fail rather than improve a coverage score.
        with self.assertRaises(KeyError):
            self.recorder.hit(self.document["actions"][0], "choose", 5)

    def test_block_span_excludes_next_siblings_indentation(self):
        """An edit to a sibling must not mark the preceding action as changed."""
        # PyYAML end marks can point at the next line's nonzero indentation column.
        self.file.write_text("actions:\n  - action: first.service\n  - action: second.service\n", encoding="utf-8")
        rows = [row for row in Recorder(self.root).rows() if row["file"] == "automation/example.yaml"]
        self.assertEqual([(row["line"], row["end_line"]) for row in rows], [(2, 2), (3, 3)])
        with patch("tools.blueprints.run_coverage.ROOT", self.root):
            missing = write_reports(rows, self.root / "report",
                                    {"automation/example.yaml": {3}}, unittest.TestResult(), "base")
        self.assertEqual([row["path"] for row in missing], ["actions/1"])

    def test_changed_nested_value_requires_its_action_and_branches(self):
        """A change inside service data must be assigned to containing YAML blocks."""
        # The action's start line alone would miss this value-only modification.
        output = self.root / "report"
        passed = unittest.TestResult()
        with patch("tools.blueprints.run_coverage.ROOT", self.root):
            missing = write_reports(self.recorder.rows(), output,
                                    {"automation/example.yaml": {14}}, passed, "base")
        self.assertTrue(missing)
        self.assertTrue(any(row["path"].endswith("sequence/0") for row in missing))
        payload = json.loads((output / "coverage.json").read_text(encoding="utf-8"))
        self.assertTrue(payload["tests_passed"])
        self.assertEqual(payload["changed_files"], ["automation/example.yaml"])
        self.assertIn("Simulated", (output / "summary.md").read_text(encoding="utf-8"))
        self.assertTrue((output / "index.html").is_file())

    def test_failed_test_run_is_not_reported_as_passed(self):
        """Failed runs still export diagnostic data without claiming success."""
        # The tests result, rather than coverage percentage, determines run success.
        result = unittest.TestResult()
        result.failures.append((self, "deliberate failure"))
        with patch("tools.blueprints.run_coverage.ROOT", self.root):
            write_reports(self.recorder.rows(), self.root / "report", {}, result, None)
        report = json.loads((self.root / "report/coverage.json").read_text(encoding="utf-8"))
        self.assertFalse(report["tests_passed"])

    def test_deleted_file_does_not_inherit_previous_path(self):
        """Reset diff file tracking at a deletion's /dev/null header."""
        # Deletion hunks must not be attributed to the preceding changed file.
        diff = "+++ b/automation/example.yaml\n@@ -14 +14 @@\n+++ /dev/null\n@@ -1,14 +0,0 @@\n"
        with patch("tools.blueprints.run_coverage.subprocess.run") as run:
            run.return_value.stdout = diff
            self.assertEqual(changed_lines("base"), {"automation/example.yaml": {14}})

    def test_gate_fails_uncovered_and_passes_covered_changes(self):
        """Exercise the CLI exit status independently of passing test results."""
        # Passing assertions alone cannot bypass uncovered changed opportunities.
        arguments = ["run_coverage.py", "--base", "base", "--thresholds", str(self.config),
                     "--output", str(self.root / "report")]
        with (patch("tools.blueprints.run_coverage.ROOT", self.root),
              patch("tools.blueprints.run_coverage.RECORDER", self.recorder),
              patch("tools.blueprints.run_coverage.changed_lines", return_value={"automation/example.yaml": {14}}),
              patch("tools.blueprints.run_coverage.unittest.defaultTestLoader.discover", return_value=unittest.TestSuite()),
              patch("tools.blueprints.run_coverage.unittest.TextTestRunner") as runner,
              patch("sys.argv", arguments), redirect_stdout(io.StringIO())):
            runner.return_value.run.return_value = unittest.TestResult()
            self.assertEqual(main(), 1)
            for point in self.recorder.points.values():
                point.hits = 1
            self.assertEqual(main(), 0)
            failed = unittest.TestResult()
            failed.failures.append((self, "deliberate failure"))
            runner.return_value.run.return_value = failed
            self.assertEqual(main(), 1)

    def test_exact_thresholds_pass_and_each_gate_can_fail_independently(self):
        """Check inclusive 90/80 boundaries and independent action/branch gates."""
        # Integer cross-multiplication avoids passing a rounded-up below-threshold score.
        rows = ([dict(kind="action", hits=int(index < 9), changed=True) for index in range(10)]
                + [dict(kind="condition", hits=int(index < 8), changed=True) for index in range(10)])
        self.assertTrue(all(gate["passed"] for gate in evaluate_gates(rows, self.thresholds, True)))
        rows[0]["hits"] = 0
        gates = {gate["name"]: gate for gate in evaluate_gates(rows, self.thresholds, True)}
        self.assertFalse(gates["changed_actions"]["passed"])
        self.assertFalse(gates["overall_actions"]["passed"])
        self.assertTrue(gates["changed_branches"]["passed"])
        rows[0]["hits"] = 1
        rows[10]["hits"] = 0
        gates = {gate["name"]: gate for gate in evaluate_gates(rows, self.thresholds, True)}
        self.assertFalse(gates["changed_branches"]["passed"])
        self.assertFalse(gates["overall_branches"]["passed"])
        self.assertTrue(gates["overall_actions"]["passed"])

    def test_no_baseline_still_enforces_global_thresholds(self):
        """Manual/new-branch runs skip only changed gates, never overall gates."""
        # A missing baseline must not be a way to bypass the global quality gate.
        rows = [dict(kind="action", hits=0, changed=False),
                dict(kind="condition", hits=0, changed=False)]
        gates = {gate["name"]: gate for gate in evaluate_gates(rows, self.thresholds, False)}
        self.assertTrue(gates["changed_actions"]["passed"])
        self.assertIsNone(gates["changed_actions"]["percentage"])
        self.assertFalse(gates["overall_actions"]["passed"])
        self.assertFalse(gates["overall_branches"]["passed"])

    def test_display_rounding_cannot_bypass_threshold(self):
        """A score that rounds to the minimum still fails if it is actually lower."""
        # 8,999/10,000 displays as 90.0% to one decimal, but is below 90%.
        rows = [dict(kind="action", hits=int(index < 8999), changed=True)
                for index in range(10000)]
        gate = evaluate_gates(rows, {"overall_actions": 90}, False)[0]
        self.assertEqual(f"{gate['percentage']:.1f}", "90.0")
        self.assertFalse(gate["passed"])

    def test_invalid_threshold_configuration_fails_closed(self):
        """Reject missing gates, non-numeric values, invalid ranges, and NaN."""
        # Invalid configuration cannot silently lower or disable a threshold.
        for value in (-1, 101, True, "90", float("nan")):
            config = dict(self.thresholds, overall_actions=value)
            self.config.write_text(json.dumps(config), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_thresholds(self.config)
        self.config.write_text("{}", encoding="utf-8")
        with self.assertRaises(ValueError):
            load_thresholds(self.config)


if __name__ == "__main__":
    unittest.main()
