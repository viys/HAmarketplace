"""Exercise Q01 identity and configured-path validation without importing a quirk."""

from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from custom_components.sonoff_device_hub.quirks import quirk_ha
from custom_components.sonoff_device_hub.quirks.quirk_ha import (
    QuirkBackup, QuirkObservation, cached_target, move_quirk_backup, plan_custom_quirk_backup,
    require_no_conflict,
)
from custom_components.sonoff_device_hub.quirks.quirk_preflight import (
    EndpointEvidence, QuirkPreflightError, QuirkTarget,
    catalog_quirk_target, configured_directory, verify_reviewed_quirk,
)
from zigpy.zcl.clusters.general import Ota
from zigpy.device import ZigbeeDevice


CANDIDATE = b'''from zigpy.quirks.v2 import QuirkBuilder
QuirkBuilder("SONOFF", "C3-FIXTURE").add_to_registry()
'''
TARGET = QuirkTarget(
    "SONOFF", "C3-FIXTURE", frozenset({1, 2}),
    (EndpointEvidence(1, 0x0104, 0x0107, frozenset({0x0000, 0x0406}), frozenset({0x0019})),),
)


class QuirkPreflightTests(unittest.TestCase):
    """Keep the compatibility decision exact and the source review separate."""

    def test_multi_model_registration(self):
        """Include both builders and their extra models in approval and conflict checks."""
        # Match the two registration chains used by a multi-model fixture.
        raw = (b'QuirkBuilder("SONOFF","TEST-A1").also_applies_to("SONOFF","TEST-A2")\n'
               b'QuirkBuilder("SONOFF","TEST-B1").also_applies_to("SONOFF","TEST-B2")\n')
        expected = {("SONOFF", "TEST-" + suffix) for suffix in ("A1", "A2", "B1", "B2")}
        target = catalog_quirk_target(raw, expected)
        self.assertEqual(target.registrations, expected)
        with self.assertRaisesRegex(QuirkPreflightError, "unsafe_quirk"):
            catalog_quirk_target(raw.replace(b'"TEST-B2"', b'model'))
        with self.assertRaisesRegex(QuirkPreflightError, "incompatible_device"):
            catalog_quirk_target(raw, expected | {("SONOFF", "missing")})
        with self.assertRaises(QuirkPreflightError):
            verify_reviewed_quirk(raw, size=len(raw), artifact_digest="0"*64, reviewed_digest="0"*64, target=target)
        with TemporaryDirectory() as scratch:
            root = Path(scratch)
            (root / "custom.py").write_bytes(b'QuirkBuilder("SONOFF","TEST-B2")')
            with self.assertRaisesRegex(QuirkPreflightError, "custom_quirk_conflict"):
                plan_custom_quirk_backup(root, target, raw)

    def test_configured_directory(self):
        """Accept only a real explicitly configured directory."""
        with TemporaryDirectory() as scratch:
            root = Path(scratch)
            directory = root / "configured-quirks"
            directory.mkdir()
            redirect = root / "redirect"
            redirect.symlink_to(directory, target_is_directory=True)
            self.assertEqual(configured_directory(str(directory)), directory)
            for path in (None, "relative", str(root / "missing"), str(redirect)):
                with self.assertRaisesRegex(QuirkPreflightError, "^quirks_not_configured$"):
                    configured_directory(path)

    def test_exact_evidence(self):
        """Reject missing firmware and mismatches in any endpoint field."""
        observed = replace(TARGET, firmware=frozenset({2}))
        TARGET.verify(observed)
        with self.assertRaisesRegex(QuirkPreflightError, "^compatibility_unknown$"):
            TARGET.verify(replace(observed, firmware=frozenset()))
        with self.assertRaisesRegex(QuirkPreflightError, "^incompatible_device$"):
            TARGET.verify(replace(observed, firmware=frozenset({3})))
        with self.assertRaisesRegex(QuirkPreflightError, "^incompatible_device$"):
            TARGET.verify(replace(observed, endpoints=(replace(TARGET.endpoints[0], device_type=0x0100),)))

    def test_reviewed_bytes(self):
        """Treat the independent digest pin as authority and validate the declared model."""
        digest = sha256(CANDIDATE).hexdigest()
        verify_reviewed_quirk(CANDIDATE, size=len(CANDIDATE), artifact_digest=digest, reviewed_digest=digest, target=TARGET)
        with self.assertRaisesRegex(QuirkPreflightError, "^unreviewed_code$"):
            verify_reviewed_quirk(CANDIDATE, size=len(CANDIDATE), artifact_digest=digest, reviewed_digest="1" * 64, target=TARGET)
        with self.assertRaisesRegex(QuirkPreflightError, "^incompatible_device$"):
            verify_reviewed_quirk(CANDIDATE, size=len(CANDIDATE), artifact_digest=digest,
                                  reviewed_digest=digest, target=replace(TARGET, model="WRONG"))

    def test_native_projection_and_conflicts(self):
        """Project exact cached firmware and reject both native and foreign custom ownership."""
        ota = {Ota.AttributeDefs.current_file_version.id: 2}
        native = SimpleNamespace(endpoints={1: SimpleNamespace(out_clusters={Ota.cluster_id: ota})}, original_signature={
            "manufacturer": "SONOFF", "model": "C3-FIXTURE",
            "endpoints": {1: {"profile_id": 0x0104, "device_type": 0x0107,
                              "input_clusters": [0, 0x0406], "output_clusters": [Ota.cluster_id]}},
        })
        observed = cached_target(native)
        TARGET.verify(observed)
        with TemporaryDirectory() as scratch:
            root = Path(scratch)
            package = root / "zhaquirks"
            builtin = package / "sonoff" / "fixture.py"
            owned = root / "custom" / "hub_fixture.py"
            base = QuirkObservation(observed, str(owned.parent), None)
            require_no_conflict(base, package)
            require_no_conflict(replace(base, selected_source=str(owned)), package, owned)
            with self.assertRaisesRegex(QuirkPreflightError, "^built_in_quirk_conflict$"):
                require_no_conflict(replace(base, selected_source=str(builtin)), package)
            with self.assertRaisesRegex(QuirkPreflightError, "^custom_quirk_conflict$"):
                require_no_conflict(replace(base, selected_source=str(owned)), package)

    def test_backup_targets_only_the_matching_file(self):
        """Keep unrelated scripts and existing backup bytes when moving the reviewed conflict."""
        with TemporaryDirectory() as scratch:
            root = Path(scratch)
            target = root / "target.py"
            unrelated = root / "other_valve.py"
            target.write_bytes(CANDIDATE)
            shared = CANDIDATE.replace(b'"C3-FIXTURE")', b'"OTHER-VALVE").applies_to("SONOFF", "OTHER-VALVE-B")')
            unrelated.write_bytes(shared)
            existing = target.with_suffix(".back")
            existing.write_bytes(b"previous backup")
            approved = plan_custom_quirk_backup(root, TARGET, CANDIDATE)
            self.assertEqual(approved.source, "target.py")
            self.assertTrue(target.is_file())
            move_quirk_backup(root, approved)
            self.assertFalse(target.exists())
            self.assertEqual((root / approved.destination).read_bytes(), CANDIDATE)
            self.assertEqual(unrelated.read_bytes(), shared)
            self.assertEqual(existing.read_bytes(), b"previous backup")
            move_quirk_backup(root, approved, restore=True)
            self.assertEqual(target.read_bytes(), CANDIDATE)

    def test_backup_allows_arbitrary_same_model_filenames(self):
        """Back up same-model conflicts even when the user chose a non-identifier name."""
        with TemporaryDirectory() as scratch:
            root = Path(scratch)
            target = root / "test-panel.py"
            target.write_bytes(CANDIDATE)
            approved = plan_custom_quirk_backup(root, TARGET, CANDIDATE)
            self.assertEqual(approved, QuirkBackup(
                "test-panel.py", "test-panel.back", sha256(CANDIDATE).hexdigest(),
            ))
            move_quirk_backup(root, approved)
            self.assertFalse(target.exists())
            self.assertEqual((root / "test-panel.back").read_bytes(), CANDIDATE)

    def test_backup_skips_only_canonical_hub_modules(self):
        """Treat non-SemVer sonoff_hub_* names as user scripts while ignoring Hub releases."""
        with TemporaryDirectory() as scratch:
            root = Path(scratch)
            owned = root / "sonoff_hub_test_panel_quirk_1_0_0.py"
            owned.write_bytes(CANDIDATE)
            self.assertIsNone(plan_custom_quirk_backup(root, TARGET, CANDIDATE))
            fake = root / "sonoff_hub_test_panel.py"
            fake.write_bytes(CANDIDATE)
            approved = plan_custom_quirk_backup(root, TARGET, CANDIDATE)
            self.assertEqual(approved.source, "sonoff_hub_test_panel.py")
            self.assertEqual(approved.destination, "sonoff_hub_test_panel.back")

    def test_shared_filtered_and_v1_same_model_scripts_are_backed_up(self):
        """Back up any root script that declares the target model, regardless of quirk shape."""
        with TemporaryDirectory() as scratch:
            root = Path(scratch)
            script = root / "conflict.py"
            for source in (
                CANDIDATE.replace(b").add_to_registry", b').applies_to("SONOFF", "OTHER").add_to_registry'),
                CANDIDATE.replace(b").add_to_registry", b").filter(lambda device: True).add_to_registry"),
                b'class Legacy:\n    signature = {MODELS_INFO: [("SONOFF", "C3-FIXTURE")]}\n',
            ):
                script.write_bytes(source)
                approved = plan_custom_quirk_backup(root, TARGET, CANDIDATE)
                self.assertEqual(approved.source, "conflict.py")
                self.assertEqual(approved.destination, "conflict.back")
                self.assertEqual(script.read_bytes(), source)
                self.assertFalse(script.with_suffix(".back").exists())

    def test_package_layouts_remain_unresolved_conflicts(self):
        """Refuse installs when the same-model script lives outside the backup basename model."""
        with TemporaryDirectory() as scratch:
            root = Path(scratch)
            package = root / "custom"
            package.mkdir()
            (package / "__init__.py").write_text("")
            script = package / "conflict.py"
            script.write_bytes(CANDIDATE)
            with self.assertRaisesRegex(QuirkPreflightError, "^custom_quirk_conflict$"):
                plan_custom_quirk_backup(root, TARGET, CANDIDATE)
            self.assertEqual(script.read_bytes(), CANDIDATE)

    def test_observes_paired_device_through_native_zha_proxy(self):
        """Follow the HA 2026.11 proxy shape without making a radio request."""
        native = Mock(spec=ZigbeeDevice)
        source = SimpleNamespace(source=SimpleNamespace(file="/config/zha_quirks/fixture.py"))
        setattr(native, quirk_ha.QUIRK_REGISTRY_ENTRY_ATTR, source)
        entry = SimpleNamespace(entry_type=None, disabled_by=None, config_entries={"gateway"},
                                identifiers={("zha", "fixture")}, connections={(quirk_ha.dr.CONNECTION_ZIGBEE, "fixture")})
        gateway = SimpleNamespace(config_entry=SimpleNamespace(entry_id="gateway"))
        hass = SimpleNamespace(data={quirk_ha.DATA_ZHA: SimpleNamespace(
            gateway_proxy=gateway, yaml_config={quirk_ha.CONF_CUSTOM_QUIRKS_PATH: "/config/zha_quirks"},
        )})
        with (
            patch.object(quirk_ha.dr, "async_get", return_value=SimpleNamespace(async_get=Mock(return_value=entry))),
            patch.object(quirk_ha, "async_get_zha_device_proxy",
                         return_value=SimpleNamespace(device=SimpleNamespace(device=native))),
            patch.object(quirk_ha, "cached_target", return_value=TARGET) as fingerprint,
            patch.object(quirk_ha.DEVICE_REGISTRY, "match_entry", return_value=source),
        ):
            observed = quirk_ha.observe_quirk(hass, "fixture")
        fingerprint.assert_called_once_with(native)
        self.assertEqual(observed, QuirkObservation(TARGET, "/config/zha_quirks", source.source.file, source.source.file))

    def test_signature_stays_raw_after_quirk_adds_a_cluster(self):
        """Use the pre-transform descriptor while reading cached firmware from the live cluster."""
        native = SimpleNamespace(manufacturer="SONOFF", model="C3-FIXTURE", endpoints={
            1: SimpleNamespace(profile_id=0x0104, device_type=0x0107,
                               in_clusters={0: None, 0x0406: None, 0xFC11: None},
                               out_clusters={Ota.cluster_id: {Ota.AttributeDefs.current_file_version.id: 2}}),
        }, original_signature={
            "manufacturer": "SONOFF", "model": "C3-FIXTURE",
            "endpoints": {1: {"profile_id": 0x0104, "device_type": 0x0107,
                              "input_clusters": [0, 0x0406], "output_clusters": [Ota.cluster_id]}},
        })
        TARGET.verify(cached_target(native))
