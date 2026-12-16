"""Verify pinned Quirk and Release resolution without public network access."""

import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from catalog_sources import resolve_card, resolve_quirk
from generate_catalog import (
    REPO_ROOT, build_from_sources, load_cards, load_yaml, main, read_baseline, stage_quirks,
    verify_remote_file,
)


def catalog_groups():
    """Split the authoring catalogs into the records a publish test must cover."""
    cards = load_cards(REPO_ROOT / "dashboard" / "catalog.yaml")
    return (
        load_yaml(REPO_ROOT / "quirks" / "catalog.yaml"),
        {key: source for key, source in cards.items() if "repository" not in source},
        {key: source for key, source in cards.items() if "repository" in source},
    )


def card_asset(key, source):
    """Use the declared filename, or the card id when the manifest omits one."""
    return source.get("asset", f"{key}.js")


class TestCatalogSources(TestCase):
    """Check source verification and reuse of published assets."""

    pin = "1" * 40
    tip = "2" * 40
    quirk = {
        "repository": "owner/upstream", "version": "1.0.0",
        "commit": pin, "file": "zhaquirks/sonoff/test.py",
    }
    script = b'QuirkBuilder("SONOFF", "Test model")\n'
    models = {("SONOFF", "Test model")}

    def test_fork_catalog_v3_uses_resolved_links(self):
        """Use a pushed fork/ref for first-party files and preserve a pinned Quirk origin."""
        origin = "https://raw.githubusercontent.com/fork/zha/" + "1" * 40 + "/quirk.py"
        def quirk(_key, source, _models, *, include_url):
            """Return a pinned, already reviewed script for a compiler fixture."""
            assert include_url
            return {"version": source["version"], "download_url": origin}, self.script

        with patch("generate_catalog.resolve_quirk", side_effect=quirk), patch(
            "generate_catalog.verify_remote_file",
        ) as verify, patch("catalog_sources.github_api", side_effect=OSError("offline")):
            doc, _ = build_from_sources({}, repository="example/fork", ref="feature/test")
            self.assertEqual(verify.call_count, 0)
            build_from_sources(
                {}, repository="example/fork", ref="feature/test",
                pages="https://pages.example.com", publish=True,
            )
        quirks, local, upstream = catalog_groups()
        authored = list((REPO_ROOT / "blueprints").rglob("*.yaml"))
        self.assertEqual(verify.call_count, len(authored) + len(local))
        for key, entry in doc["blueprints"].items():
            self.assertTrue(entry["import_url"].startswith(
                "https://github.com/example/fork/blob/feature/test/extensions/blueprints/",
            ))
            self.assertTrue(entry["import_url"].endswith(f"/{key}.yaml"))
        for key, source in quirks.items():
            self.assertEqual(
                doc["quirks"][key]["download_url"],
                f"https://raw.githubusercontent.com/{source['repository']}/{source['commit']}/{source['file']}",
            )
            self.assertNotIn("sha256", doc["quirks"][key])
        for key, source in local.items():
            self.assertTrue(doc["dashboard"][key]["download_url"].endswith(
                f"/feature/test/extensions/dashboard/sonoff/{card_asset(key, source)}",
            ))
        for key in upstream:
            self.assertIsNone(doc["dashboard"][key]["download_url"])

    def test_pushed_repository_resolves_links_and_keeps_digest(self):
        """A pushed ref supplies install links; Pages and fork Quirks share one digest."""
        quirks, local, upstream = catalog_groups()
        devices = load_yaml(REPO_ROOT / "devices" / "catalog.yaml")
        declared = {}
        for device in devices.values():
            for quirk_id in device.get("quirks") or []:
                declared.setdefault(quirk_id, []).append(f'QuirkBuilder("SONOFF", "{device["model"]}")')
        scripts = {
            source["file"]: ("\n".join(declared[key]) + "\n").encode()
            for key, source in quirks.items()
        }
        files = {
            path.relative_to(REPO_ROOT).as_posix(): path.read_bytes()
            for path in (REPO_ROOT / "blueprints").rglob("*.yaml")
        }
        for key, source in local.items():
            relative = f"dashboard/sonoff/{card_asset(key, source)}"
            files[relative] = (REPO_ROOT / relative).read_bytes()
        sample = next(path for path in files if path.startswith("dashboard/sonoff/"))
        sample_blueprint = next(path for path in files if path.startswith("blueprints/"))

        def api(route, payload=True):
            """Answer Quirk ancestry and each curated card Release without GitHub."""
            if route.endswith("/releases/latest"):
                if not payload:
                    raise OSError("rate limited")
                repo = route.split("repos/", 1)[1].split("/releases/", 1)[0]
                key, source = next(item for item in upstream.items() if item[1]["repository"] == repo)
                asset = card_asset(key, source)
                url = f"https://github.com/{repo}/releases/download/v1.2.3/{asset}"
                return {"id": 9, "tag_name": "v1.2.3", "draft": False, "prerelease": False, "assets": [
                    {"name": asset, "browser_download_url": url, "size": 128},
                ]}
            pr = int(route.split("/pulls/")[1].split("/")[0])
            commit = next(source["commit"] for source in quirks.values() if source["pr"] == pr)
            return {"head": {"sha": commit, "repo": {"full_name": "zigpy/zha-device-handlers"}}}

        def body(url, headers=None, *, missing=(), changed=()):
            """Serve pushed bytes, or the missing and unpushed failures under test."""
            del headers
            relative = next((item for item in sorted(files, key=len, reverse=True) if url.endswith("/" + item)), "")
            if relative in missing:
                raise OSError("missing")
            if relative in changed:
                return b"not pushed\n"
            if relative:
                return files[relative]
            quirk = next((item for item in scripts if url.endswith("/" + item)), "")
            if quirk:
                return scripts[quirk]
            raise OSError("missing " + url)

        def build(previous=None, pages=None, *, publish=False, **download_args):
            """Generate one catalog from the fake published branch."""
            payload = download_args.get("release", True)
            served = {
                key: download_args[key] for key in ("missing", "changed") if key in download_args
            }

            def fetch(url, headers=None):
                """Return the staged branch bytes for both download call sites."""
                return body(url, headers, **served)

            with patch("catalog_sources.github_api", side_effect=lambda route: api(route, payload)), patch(
                "catalog_sources.download", side_effect=fetch,
            ), patch("generate_catalog.download", side_effect=fetch):
                return build_from_sources(
                    previous or {}, repository="example/fork", ref="feature/test", pages=pages, publish=publish,
                )[0]

        doc = build(publish=True)
        for key, entry in doc["blueprints"].items():
            self.assertTrue(entry["import_url"].startswith(
                "https://github.com/example/fork/blob/feature/test/extensions/blueprints/",
            ))
            self.assertTrue(entry["import_url"].endswith(f"/{key}.yaml"))
        for key, source in quirks.items():
            self.assertEqual(
                doc["quirks"][key]["download_url"],
                f"https://raw.githubusercontent.com/zigpy/zha-device-handlers/{source['commit']}/{source['file']}",
            )
            self.assertNotIn("sha256", doc["quirks"][key])
        for key, source in local.items():
            self.assertTrue(doc["dashboard"][key]["download_url"].endswith(
                "/dashboard/sonoff/" + card_asset(key, source),
            ))
        for key, source in upstream.items():
            asset = card_asset(key, source)
            self.assertEqual(
                doc["dashboard"][key]["download_url"],
                f"https://github.com/{source['repository']}/releases/download/v1.2.3/{asset}",
            )
            self.assertEqual(doc["dashboard"][key]["version"], "1.2.3")
        pages = build(pages="https://pages.example.com", publish=True)
        for key, source in quirks.items():
            self.assertEqual(
                pages["quirks"][key]["download_url"],
                f"https://pages.example.com/quirks/{key}/{source['version']}/quirk.py",
            )
            self.assertNotIn("sha256", pages["quirks"][key])
        fallback = build(previous=doc, release=None, publish=True)
        for key in upstream:
            self.assertEqual(fallback["dashboard"][key]["download_url"], doc["dashboard"][key]["download_url"])
        self.assertTrue(build(missing={sample})["dashboard"][next(iter(local))]["download_url"].endswith("/" + sample))
        with self.assertRaisesRegex(ValueError, "could not read"):
            build(pages="https://pages.example.com", publish=True, missing={sample})
        with self.assertRaisesRegex(ValueError, "differs"):
            build(pages="https://pages.example.com", publish=True, changed={sample_blueprint})
        with TemporaryDirectory() as directory:
            output = Path(directory) / "catalog.json"
            output.write_text("keep\n", encoding="utf-8")
            args = ["generate_catalog", "--repository", "example/fork", "--ref", "feature/test", "--output", str(output)]
            with patch.object(sys, "argv", args), patch(
                "catalog_sources.github_api", side_effect=lambda route: api(route),
            ), patch("catalog_sources.download", side_effect=lambda url, headers=None: body(url, missing={sample})), patch(
                "generate_catalog.download", side_effect=lambda url, headers=None: body(url, missing={sample}),
            ):
                self.assertEqual(main(), 0)
            self.assertIn('"schema_version": 1', output.read_text(encoding="utf-8"))
            output.write_text("keep\n", encoding="utf-8")
            args = [
                "generate_catalog", "--repository", "example/fork", "--ref", "feature/test",
                "--output", str(output), "--published-url", "https://pages.example.com/catalog.json",
            ]
            with patch.object(sys, "argv", args), patch("generate_catalog.read_baseline", return_value=({}, False)), patch(
                "catalog_sources.github_api", side_effect=lambda route: api(route),
            ), patch("catalog_sources.download", side_effect=lambda url, headers=None: body(url, missing={sample})), patch(
                "generate_catalog.download", side_effect=lambda url, headers=None: body(url, missing={sample}),
            ):
                self.assertEqual(main(), 1)
            self.assertEqual(output.read_text(encoding="utf-8"), "keep\n")

    def test_remote_file_missing_or_different_fails(self):
        """Reject missing files and a remote branch whose content differs from the working tree."""
        path = next((REPO_ROOT / "dashboard/sonoff").glob("*.js"))
        with patch("generate_catalog.download", side_effect=OSError("missing")), self.assertRaisesRegex(ValueError, "could not read"):
            verify_remote_file("https://example.com/card.js", path)
        with patch("generate_catalog.download", return_value=b"changed"), self.assertRaisesRegex(ValueError, "differs"):
            verify_remote_file("https://example.com/card.js", path)

    def test_fork_pr_uses_pin(self):
        """The fetched file is from the reviewed commit in the PR's head repo."""
        metadata = [{"head": {"sha": self.tip, "repo": {"full_name": "fork/upstream"}}}, [{"sha": self.pin}]]
        with patch("catalog_sources.github_api", side_effect=metadata), patch("catalog_sources.download", return_value=self.script) as get:
            entry, raw = resolve_quirk("sonoff.test", {**self.quirk, "pr": 17}, self.models)
        get.assert_called_once_with(f"https://raw.githubusercontent.com/fork/upstream/{self.pin}/zhaquirks/sonoff/test.py")
        self.assertNotIn("sha256", entry)
        self.assertEqual(raw, self.script)

    def test_also_applies_to_counts_as_model(self):
        """A v2 builder chain registers every also_applies_to model."""
        script = b'QuirkBuilder("SONOFF", "Primary").also_applies_to("SONOFF", "Alias")\n'
        models = {("SONOFF", "Primary"), ("SONOFF", "Alias")}
        with patch("catalog_sources.github_api", return_value={"head": {"sha": self.pin, "repo": {"full_name": "fork/upstream"}}}), patch(
            "catalog_sources.download", return_value=script,
        ):
            resolve_quirk("sonoff.test", {**self.quirk, "pr": 17}, models)

    def test_advanced_branch_uses_pin(self):
        """A newer branch tip confirms ancestry without replacing the pin."""
        with patch("catalog_sources.github_api", side_effect=[{"commit": {"sha": self.tip}}, {"status": "ahead"}]), patch("catalog_sources.download", return_value=self.script) as get:
            resolve_quirk("sonoff.test", {**self.quirk, "branch": "feature/test"}, self.models)
        self.assertIn(f"/{self.pin}/", get.call_args.args[0])

    def test_invalid_pin_path_and_model_fail(self):
        """Reject unsafe paths, unrelated commits, and mismatched model literals."""
        for source in ({"commit": "bad"}, {"file": "../quirk.py"}):
            with self.assertRaises(ValueError):
                resolve_quirk("sonoff.test", {**self.quirk, "pr": 17, **source}, self.models)
        with patch("catalog_sources.github_api", side_effect=[{"commit": {"sha": self.tip}}, {"status": "diverged"}]):
            with self.assertRaisesRegex(ValueError, "does not belong"):
                resolve_quirk("sonoff.test", {**self.quirk, "branch": "feature"}, self.models)
        with patch("catalog_sources.github_api", return_value={"commit": {"sha": self.pin}}), patch("catalog_sources.download", return_value=b'QuirkBuilder("SONOFF", "Different")'):
            with self.assertRaisesRegex(ValueError, "missing target identities"):
                resolve_quirk("sonoff.test", {**self.quirk, "branch": "feature"}, self.models)

    def test_release_lookup_keeps_last_valid_asset(self):
        """Stable release advances, while transient and missing assets keep a valid baseline."""
        card = {"repository": "owner/card", "asset": "test.js"}
        url = "https://github.com/owner/card/releases/download/v1.2.0/test.js"
        latest = {"id": 42, "tag_name": "v1.2.0", "draft": False, "prerelease": False,
                  "assets": [{"name": "test.js", "browser_download_url": url, "size": 128}]}
        with patch("catalog_sources.github_api", return_value=latest):
            released = resolve_card("test", card, {}, Path())
        self.assertEqual(released["version"], "1.2.0")
        with patch("catalog_sources.github_api", return_value={**latest, "assets": []}):
            self.assertEqual(resolve_card("test", card, released, Path()), released)
        with patch("catalog_sources.github_api", side_effect=OSError("rate limited")):
            self.assertEqual(resolve_card("test", card, released, Path()), released)
            self.assertIsNone(resolve_card("test", card, {}, Path())["release"])
            self.assertIsNone(resolve_card("test", {**card, "asset": "other.js"}, released, Path())["release"])
            # A v3 baseline stores only the resolved URL, not the Release object.
            retained = resolve_card("test", card, {"download_url": url, "version": "1.2.0"}, Path())
        self.assertEqual(retained["release"]["url"], url)
        self.assertEqual(retained["version"], "1.2.0")

    def test_local_card_version_comes_from_js(self):
        """The local manifest carries no version or license, and the JS owns its version."""
        local = {
            key: source
            for key, source in load_cards(REPO_ROOT / "dashboard/catalog.yaml").items()
            if "repository" not in source
        }
        self.assertTrue(local)
        for key, source in local.items():
            self.assertNotIn("version", source)
            self.assertNotIn("license", source)
            version = resolve_card(key, source, {}, REPO_ROOT)["version"]
            script = REPO_ROOT / "dashboard/sonoff" / source.get("asset", f"{key}.js")
            self.assertEqual(script.read_bytes().splitlines()[0], f"// sonoff_version: {version}".encode())
        key, source = next(iter(local.items()))
        with TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "dashboard/sonoff" / "custom.js"
            path.parent.mkdir(parents=True)
            for raw in (b"export {};", b"// sonoff_version: 1.0.0\n// sonoff_version: 2.0.0\n"):
                path.write_bytes(raw)
                with self.assertRaisesRegex(ValueError, "expected one"):
                    resolve_card(key, {**source, "asset": "custom.js"}, {}, root)
            path.write_bytes(b"// sonoff_version: 2.0.0\nexport {};\n")
            self.assertEqual(resolve_card(key, {**source, "asset": "custom.js"}, {}, root)["version"], "2.0.0")

    def test_grouped_manifest_rejects_duplicate_card_ids(self):
        """Dashboard IDs are unique across both authoring groups."""
        with TemporaryDirectory() as directory:
            path = Path(directory) / "catalog.yaml"
            path.write_text("upstream: {duplicate: {repository: owner/card}}\nsonoff: {duplicate: {}}\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "duplicate card"):
                load_cards(path)

    def test_stage_keeps_older_versions_and_replaces_the_same_path(self):
        """Keep an older version file and allow the current version path to change."""
        relative = "quirks/sonoff.test/1.0.0/quirk.py"
        newer = "quirks/sonoff.test/1.1.0/quirk.py"
        second_raw = self.script + b"# new\n"
        old = {"quirks": {"sonoff.test": {"version": "1.0.0"}}}
        current = {"quirks": {"sonoff.test": {"version": "1.1.0"}}}
        with TemporaryDirectory() as directory:
            root = Path(directory)
            with patch("generate_catalog.download", return_value=self.script):
                stage_quirks(root, "https://example.com", old, current, {newer: second_raw})
            self.assertEqual((root / relative).read_bytes(), self.script)
            self.assertEqual((root / newer).read_bytes(), second_raw)
            replaced = self.script + b"# replaced\n"
            stage_quirks(root, "https://example.com", old, old, {relative: replaced})
            self.assertEqual((root / relative).read_bytes(), replaced)
            self.assertFalse((root / "quirk-checksums.json").exists())

    def test_newer_schema_is_not_replaced_by_this_schema(self):
        """Reject a downgrade and accept a baseline that already uses this schema."""
        with patch("generate_catalog.download", return_value=b'{"schema_version": 2, "revision": 3}'):
            with self.assertRaisesRegex(ValueError, "refusing to replace catalog schema 2 with schema 1"):
                read_baseline(None, "https://example.com/catalog.json", False)
        published = json.dumps({
            "schema_version": 1, "revision": 4,
            "devices": [{"quirks": ["sonoff.snzb02dr2"]}],
        }).encode()
        with patch("generate_catalog.download", return_value=published):
            document, legacy = read_baseline(None, "https://example.com/catalog.json", False)
            self.assertEqual(document["schema_version"], 1)
            self.assertEqual(document["devices"][0]["quirks"], ["sonoff.snzb02dr2"])
            self.assertNotIn("revision", document)
            self.assertTrue(legacy)

    def test_publish_revision_and_rollback(self):
        """Keep identical output and publish a different previous snapshot."""
        url = "https://example.com/catalog.json"
        previous = {"schema_version": 1, "devices": [{"id": "test"}]}
        restore = {"schema_version": 1, "devices": [{"id": "old"}]}
        with TemporaryDirectory() as directory:
            output = Path(directory) / "catalog.json"
            args = ["generate_catalog", "--repository", "owner/repo", "--output", str(output), "--published-url", url]
            with patch.object(sys, "argv", args), patch("generate_catalog.read_baseline", return_value=(previous, False)), patch(
                "generate_catalog.build_from_sources", return_value=(previous, {}),
            ), patch("generate_catalog.stage_quirks") as stage:
                self.assertEqual(main(), 0)
                stage.assert_not_called()
                self.assertEqual(json.loads(output.read_bytes()), previous)
            with patch.object(sys, "argv", [*args, "--rollback"]), patch(
                "generate_catalog.read_baseline", side_effect=[(previous, False), (restore, False)],
            ), patch("generate_catalog.validate_catalog"), patch("generate_catalog.stage_quirks") as stage:
                self.assertEqual(main(), 0)
                stage.assert_called_once()
                self.assertEqual(json.loads(output.read_bytes()), restore)
            kept = output.read_bytes()
            with patch.object(sys, "argv", [*args, "--rollback"]), patch(
                "generate_catalog.read_baseline", side_effect=[(previous, False), (previous, False)],
            ), patch("generate_catalog.validate_catalog"), patch("generate_catalog.stage_quirks") as stage:
                self.assertEqual(main(), 1)
                stage.assert_not_called()
                self.assertEqual(output.read_bytes(), kept)

    def test_missing_published_quirk_is_staged_again(self):
        """Republish when the catalog JSON matches but its quirk file is gone."""
        url = "https://example.com/catalog.json"
        relative = "quirks/swv2c-quirk/1.0.0/quirk.py"
        catalog = {
            "schema_version": 1, "devices": [],
            "quirks": {"swv2c-quirk": {
                "version": "1.0.0", "download_url": f"https://example.com/{relative}",
            }},
        }
        with TemporaryDirectory() as directory:
            root = Path(directory)
            output = root / "catalog.json"
            flag = root / "github.out"
            args = ["generate_catalog", "--repository", "owner/repo", "--output", str(output), "--published-url", url]
            with patch.object(sys, "argv", args), patch.dict(os.environ, {"GITHUB_OUTPUT": str(flag)}), patch(
                "generate_catalog.read_baseline", return_value=(catalog, False),
            ), patch("generate_catalog.build_from_sources", return_value=(catalog, {relative: b"print('swv')\n"})), patch(
                "generate_catalog.validate_catalog",
            ), patch("generate_catalog.download", side_effect=OSError("missing")):
                self.assertEqual(main(), 0)
            self.assertEqual((root / relative).read_bytes(), b"print('swv')\n")
            self.assertIn("changed=true", flag.read_text(encoding="utf-8"))

    def test_present_published_quirks_are_not_republished(self):
        """Leave Pages alone when the same quirk file is still being served."""
        url = "https://example.com/catalog.json"
        relative = "quirks/swv2c-quirk/1.0.0/quirk.py"
        catalog = {
            "schema_version": 1, "devices": [],
            "quirks": {"swv2c-quirk": {
                "version": "1.0.0", "download_url": f"https://example.com/{relative}",
            }},
        }
        with TemporaryDirectory() as directory:
            root = Path(directory)
            output = root / "catalog.json"
            flag = root / "github.out"
            args = ["generate_catalog", "--repository", "owner/repo", "--output", str(output), "--published-url", url]
            with patch.object(sys, "argv", args), patch.dict(os.environ, {"GITHUB_OUTPUT": str(flag)}), patch(
                "generate_catalog.read_baseline", return_value=(catalog, False),
            ), patch("generate_catalog.build_from_sources", return_value=(catalog, {relative: b"print('swv')\n"})), patch(
                "generate_catalog.download", return_value=b"print('swv')\n"), patch(
                "generate_catalog.stage_quirks",
            ) as stage:
                self.assertEqual(main(), 0)
            stage.assert_not_called()
            self.assertFalse((root / relative).exists())
            self.assertIn("changed=false", flag.read_text(encoding="utf-8"))

