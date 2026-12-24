"""Check selection against production without network access."""

from contextlib import redirect_stderr, redirect_stdout
from hashlib import sha256
from io import StringIO
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tools.catalog.tests.diagnostics import CatalogTestCase

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from catalog_sources import resolve_card
from generate_catalog import build_from_sources, current_digests, validate_catalog
from publication import KINDS, production_devices, publication_plan


class PublicationTests(CatalogTestCase):
    """Exercise mixed actions, including third-party fallback."""

    def test_platform_correction(self):
        """Only verified retained files can acquire corrected bindings."""
        old = dict(id="panel", blueprints={"link": ["zha"]})
        new = dict(id="panel", blueprints={"link": ["zha", "mqtt"]})
        plan = dict(blueprints={"link": "keep"}, quirks={}, dashboard={})
        # A source-only change or downgrade cannot expose unreleased features.
        self.assertEqual(production_devices([old], [new], plan), [old])
        self.assertEqual(production_devices([old], [new], plan, {"link"}), [new])
        plan["blueprints"]["link"] = "hold-downgrade"
        self.assertEqual(production_devices([old], [new], plan, {"link"}), [old])

    def test_mixed_actions_and_retry(self):
        """Every resource type uses numeric version ordering and logs its decision."""
        old = {kind: {key: {"version": "1.0.9"} for key in ("same", "up", "down", "gone")} for kind in KINDS}
        versions = {"same": "1.0.9", "up": "1.0.10", "down": "1.0.8", "first": "1.0.0"}
        new = {kind: {key: {"version": value} for key, value in versions.items()} for kind in KINDS}
        log = StringIO()
        with redirect_stdout(log), redirect_stderr(log):
            plan = publication_plan(old, new)
        for kind in KINDS:
            self.assertEqual(plan[kind], dict(same="keep", up="upgrade", down="hold-downgrade",
                                              first="add", gone="remove"))
            for key, action in plan[kind].items():
                before = old[kind].get(key, {}).get("version", "-")
                self.assertIn(f"{kind}/{key} {before} -> {versions.get(key, '-')} {action}", log.getvalue())
            # A repeat still warns on downgrade but cannot overwrite production.
            old[kind].pop("gone")
            old[kind].update(up=new[kind]["up"], first=new[kind]["first"])
        for kind, actions in publication_plan(old, new).items():
            self.assert_diagnostic(f"{kind}/down 1.0.9 -> 1.0.8 hold-downgrade")
            self.assertEqual(set(actions.values()), {"keep", "hold-downgrade"})

    def test_external_release(self):
        """Only a valid higher release can replace the published URL."""
        old = {"version": "1.0.0", "download_url": "https://github.com/other/repo/releases/download/v1.0.0/card.js"}
        for tag, expected in [("v1.1.0", "upgrade"), ("v1.0.0", "keep"),
                              ("latest", "hold-unresolved"), (None, "hold-unresolved")]:
            url = f"https://github.com/org/repo/releases/download/{tag}/card.js"
            latest = dict(tag_name=tag, draft=False, prerelease=False, id=1,
                          assets=[dict(name="card.js", browser_download_url=url, size=1)])
            with patch("catalog_sources.github_api", return_value=latest, side_effect=None if tag else TimeoutError("offline")):
                card = resolve_card("card", {"repository": "org/repo"}, old, Path("."))
            sources = dict(blueprints={}, quirks={}, dashboard={"card": card})
            plan = publication_plan({"dashboard": {"card": old}}, sources)
            self.assertEqual(plan["dashboard"]["card"], expected)
            if expected == "hold-unresolved":
                if tag is None:
                    self.assert_diagnostic("WARNING: card: latest release not refreshed (offline)")
                else:
                    # A real release with a non-SemVer tag is resolved but cannot be promoted.
                    self.assertEqual(card["release"]["tag"], tag)
                    self.assertNotIn("version", card)
                self.assert_diagnostic("dashboard/card 1.0.0 -> - hold-unresolved")
                with self.assertRaisesRegex(ValueError, "unverified version: dashboard/card"):
                    publication_plan({}, sources)

    def test_artwork_changes_without_unlocking_associations(self):
        """Allow a picture to change or disappear while the extension version is held."""
        old = dict(id="shared", model="X", blueprints={"held": ["zha"]}, image="https://example.org/v1.png")
        new = dict(id="shared", model="X", image="devices/images/v2.png")
        plan = dict(blueprints={"held": "keep"}, quirks={}, dashboard={})
        self.assertEqual(production_devices([old], [new], plan), [dict(old, image=new["image"])])
        del new["image"]
        self.assertNotIn("image", production_devices([old], [new], plan)[0])

    def test_rename_and_device_conflicts(self):
        """Retire empty devices and reject incompatible changes to shared rules."""
        old = dict(id="shared", model="X", blueprints={"old": ["zha"]}, quirks=["held"])
        new = dict(id="shared", model="X", blueprints={"new": ["zha"]}, quirks=[])
        plan = dict(blueprints={"old": "remove", "new": "add"}, quirks={"held": "keep"}, dashboard={})
        self.assertEqual(production_devices([old], [new], plan), [dict(old, blueprints={"new": ["zha"]})])
        self.assertEqual(production_devices([dict(old, quirks=[])], [], plan), [])
        with self.assertRaisesRegex(ValueError, "conflicting"):
            production_devices([old], [dict(new, model="Y")], plan)

    def test_group_published_models(self):
        """Regroup identical held bindings without widening any match or changing the backup."""
        from generate_catalog import migrate_blueprint_bindings
        original = {"devices": [
            dict(id=model.lower(), manufacturer="SONOFF", model=model, blueprints={}, quirks=["held"],
                 match_rules=[dict(id=model.lower(), integration="zha", predicates={"model": model})])
            for model in ("A", "B")
        ]}
        # The old site has scalar models and unrelated rule IDs.
        old = migrate_blueprint_bindings(original, {})["devices"]
        group = dict(old[0], id="group", model=["A", "B"],
                     match_rules=[dict(d["match_rules"][0], id="group-" + d["id"]) for d in old])
        plan = {"quirks": {"held": "keep"}, "blueprints": {}, "dashboard": {}}
        self.assertEqual(production_devices(old, [group], plan), [group])
        self.assertEqual(original["devices"][0]["model"], "A")
        old[1]["quirks"] = []
        with self.assertRaisesRegex(ValueError, "conflicting device"):
            production_devices(old, [group], plan)

    def test_legacy_and_blocked_cards_during_blueprint_upgrade(self):
        """A card outage must not prevent a separate upgrade or restore a blocked URL."""
        base = "https://owner.github.io/repo"
        devices = [dict(id="demo", manufacturer="SONOFF", model=["Demo"], quirks=[], blueprints={"demo": ["zha"]},
                        dashboard=["card"], match_rules=[dict(id="zha-demo", integration="zha",
                        predicates=dict(manufacturer="SONOFF", model="Demo"))])]
        old_bp = dict(version="1.0.0", import_url=base + "/blueprints/automation/sonoff/demo.yaml")
        prefix = "https://github.com/org/repo/releases/download/"
        root = Path(self.enterContext(TemporaryDirectory()))
        blueprint = root / "blueprints/automation/sonoff/demo.yaml"
        blueprint.parent.mkdir(parents=True)
        blueprint.write_text('blueprint: {description: "version: 1.1.0"}')
        self.enterContext(patch("generate_catalog.REPO_ROOT", root))
        self.enterContext(patch("generate_catalog.BLUEPRINTS_ROOT", root / "blueprints"))
        self.enterContext(patch("generate_catalog.load_devices", return_value=devices))
        self.enterContext(patch("generate_catalog.load_yaml", return_value={}))
        self.enterContext(patch("generate_catalog.verify_remote_file"))

        for tag, blocked, latest, expected in (
            (None, [], None, None),
            (None, [], "v2.0.0", "2.0.0"),
            ("stable", [], "v2.0.0", "stable"),
            ("v1.0.0", [], None, "1.0.0"),
            ("v1.0.0", ["v1.0.0"], None, None),
            ("v1.0.0", ["v1.0.0"], "v1.0.0", None),
            ("v1.0.0", ["v1.0.0"], "v2.0.0", "2.0.0"),
        ):
            # Use the real upstream resolver and Hub contract with isolated source inputs.
            source = dict(repository="org/repo", title="Card", integrations=["zha"], blocked_tags=blocked)
            card = dict(title="Card", integrations=["zha"], version=tag and tag.removeprefix("v"),
                        download_url=tag and prefix + tag + "/card.js")
            old = dict(schema_version=1, devices=devices, quirks={}, blueprints={"demo": old_bp},
                       dashboard={"card": card})
            validate_catalog(old)
            release = dict(tag_name=latest, draft=False, prerelease=False, id=2,
                           assets=[dict(name="card.js", browser_download_url=prefix + str(latest) + "/card.js", size=1)])
            with self.subTest(tag=tag, blocked=blocked, latest=latest), patch(
                "generate_catalog.load_cards", return_value={"card": source},
            ), patch(
                "catalog_sources.github_api", return_value=release, side_effect=None if latest else TimeoutError("offline"),
            ):
                result, blobs = build_from_sources(old, repository="owner/repo", pages=base,
                                                   publish=True, host_on_pages=True, live={})
                self.assertEqual(result["blueprints"]["demo"]["version"], "1.1.0")
                published = result["dashboard"]["card"]
                self.assertEqual(published["version"], expected)
                self.assertEqual(published["download_url"], None if expected is None else
                                 prefix + ("v2.0.0" if expected == "2.0.0" else tag) + "/card.js")
                self.assertEqual(result["devices"], devices)
                if expected is None:
                    digest = current_digests(result, blobs, base)["dashboard"]["card"]
                    self.assertEqual(digest, {"version": "", "sha256": sha256(b"").hexdigest()})
        self.assert_diagnostic("WARNING: demo/demo blueprint.input uncertain integration")
        self.assert_diagnostic("WARNING: card: latest release not refreshed (offline)")
        self.assert_diagnostic("WARNING: card: latest release not refreshed (no allowed stable release)")
        self.assert_diagnostic("dashboard/card - -> - hold-unresolved")
        self.assert_diagnostic("dashboard/card stable -> 2.0.0 hold-unresolved")
