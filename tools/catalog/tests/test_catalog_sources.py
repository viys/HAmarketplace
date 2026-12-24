"""Verify pinned Quirk and Release resolution without public network access."""

from io import StringIO
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import quote

from tools.catalog.tests.diagnostics import FIXTURE_ROOT, CatalogTestCase

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from catalog_sources import download, resolve_card, resolve_quirk
from generate_catalog import (
    REPO_ROOT, check_blueprint_inputs, load_devices, build_catalog, build_from_sources, load_cards, load_yaml, main, read_baseline, stage_quirks,
    verify_remote_file,
)


def catalog_groups(root=REPO_ROOT):
    """Split the authoring catalogs into the records a publish test must cover."""
    cards = load_cards(root / "dashboard" / "catalog.yaml")
    return (
        load_yaml(root / "quirks" / "catalog.yaml"),
        {key: source for key, source in cards.items() if "repository" not in source},
        {key: source for key, source in cards.items() if "repository" in source},
    )


def card_asset(key, source):
    """Use the declared filename, or the card id when the manifest omits one."""
    return source.get("asset", f"{key}.js")


class PartialResponse:
    """Return short reads so download() must keep reading until the body ends."""

    def __init__(self, data, *, chunk=7, content_length=None, status=200, stop_at=None):
        """Serve one in-memory body with an optional declared length."""
        self._data = data
        self._offset = 0
        self._chunk = chunk
        self._stop = stop_at
        self.status = status
        self.headers = {}
        if content_length is not None:
            self.headers["Content-Length"] = str(content_length)

    def read(self, amt=None):
        """Give back at most one short chunk, even when more bytes remain."""
        if self._stop is not None and self._offset >= self._stop:
            return b""
        remaining = self._data[self._offset:]
        if amt is None:
            piece = remaining
        else:
            piece = remaining[: min(amt, self._chunk)]
        if self._stop is not None:
            piece = piece[: self._stop - self._offset]
        self._offset += len(piece)
        return piece

    def __enter__(self):
        """Use the same response object as the download context manager."""
        return self

    def __exit__(self, *_args):
        """Leave the in-memory body available for assertions after download."""
        return False


class TestCatalogSources(CatalogTestCase):
    """Check source verification and reuse of published assets."""

    pin = "1" * 40
    tip = "2" * 40
    quirk = {
        "repository": "owner/upstream", "version": "1.0.0",
        "commit": pin, "file": "zhaquirks/sonoff/test.py",
    }
    script = b'QuirkBuilder("SONOFF", "Test model")\n'
    models = {("SONOFF", "Test model")}

    def test_download_keeps_reading_short_chunks(self):
        """A single short HTTP read must not be treated as the complete body."""
        body = self.script * 40
        response = PartialResponse(body, chunk=11, content_length=len(body))
        with patch("catalog_sources.urlopen", return_value=response):
            self.assertEqual(download("https://example.com/quirk.py"), body)

    def test_download_resumes_a_truncated_body(self):
        """Continue with Range when the first response ends before Content-Length."""
        body = b"complete-body-with-more-bytes"

        def open_response(request, timeout=25):
            """Serve the first bytes, then the remainder as a partial response."""
            del timeout
            if (header := request.get_header("Range")):
                start = int(header.removeprefix("bytes=").split("-", 1)[0])
                piece = body[start:]
                response = PartialResponse(piece, chunk=4, content_length=len(piece), status=206)
                response.headers["Content-Range"] = f"bytes {start}-{len(body) - 1}/{len(body)}"
                return response
            return PartialResponse(body, chunk=4, content_length=len(body), stop_at=10)

        with patch("catalog_sources.urlopen", side_effect=open_response):
            self.assertEqual(download("https://example.com/quirk.py"), body)

    def test_download_rejects_truncated_declared_length(self):
        """Fail after repeated transfers that never match Content-Length."""
        body = b"complete-body"
        with patch(
            "catalog_sources.urlopen",
            side_effect=lambda *_args, **_kwargs: PartialResponse(body[:5], chunk=5, content_length=len(body)),
        ), self.assertRaisesRegex(ValueError, "incomplete response"):
            download("https://example.com/quirk.py")

    def test_download_rejects_empty_and_oversized_bodies(self):
        """Keep the existing empty and upper size limits after a complete read."""
        with patch("catalog_sources.urlopen", return_value=PartialResponse(b"", content_length=0)), self.assertRaisesRegex(
            ValueError, "invalid response size",
        ):
            download("https://example.com/empty")
        oversized = PartialResponse(b"x" * 20, chunk=8, content_length=20)
        with patch("catalog_sources.MAX_DOWNLOAD", 16), patch(
            "catalog_sources.urlopen", return_value=oversized,
        ), self.assertRaisesRegex(ValueError, "invalid response size"):
            download("https://example.com/large")

    def selector_devices(self):
        """Provide fresh devices with different bindings for the same Blueprint."""
        # Keep selector behavior independent of the products currently in the catalog.
        manifest = {
            "panel": {"model": "PANEL", "integrations": ["zha", "mqtt"], "blueprints": {"demo": ["zha", "mqtt"]}},
            "valve": {"model": "VALVE", "integrations": ["zha", "mqtt"], "blueprints": {"demo": ["zha"]}},
        }
        with patch("generate_catalog.load_yaml", return_value=manifest):
            devices = {d["id"]: d for d in load_devices(Path("devices.yaml"))}
            return devices["panel"], devices["valve"]

    def test_model_groups(self):
        """Expand all variants into precise rules with unique IDs and reject bad source lists."""
        manifest = {"fixture": {"model": ["A", "B"], "integrations": ["zha", "mqtt"]}}
        with patch("generate_catalog.load_yaml", return_value=manifest):
            # Only the catalog device holds an array. Each predicate is a scalar.
            device, = load_devices(Path("devices.yaml"))
            rules = device["match_rules"]
            self.assertEqual(device["model"], ["A", "B"])
            self.assertEqual(len({r["id"] for r in rules}), 4)
            for kind, field in (("zha", "model"), ("mqtt", "model_id")):
                self.assertEqual([r["predicates"][field] for r in rules if r["integration"] == kind], ["A", "B"])
            manifest["fixture"]["model"] = "A"
            self.assertEqual(load_devices(Path("devices.yaml"))[0]["model"], ["A"])
            for invalid in ([], ["A", "A"], [" "], ["A", 2], None):
                manifest["fixture"]["model"] = invalid
                with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, "model"):
                    load_devices(Path("devices.yaml"))

    def test_selector_evidence(self):
        """Check grouped filters independently for each model and input."""
        key = "demo"
        panel, valve = self.selector_devices()
        # A descriptive MQTT model must not be used as a ZHA identity.
        options = [{"integration": "zha", "model": "PANEL"},
                   {"integration": "mqtt", "model_id": "PANEL", "model": "VALVE"}]
        target = {"model": "VALVE"}
        fields = {"panel": {"selector": {"device": {"filter": options}}},
                  "valve": {"selector": {"device": {"filter": target}}}}
        inputs = {"group": {"input": fields}}
        with patch("sys.stderr", new_callable=StringIO) as log:
            check_blueprint_inputs(key, inputs, [panel, valve])
            self.assertIn("valve blueprint.input.group.valve uncertain", log.getvalue())
            self.assertNotIn("candidate", log.getvalue())
            target["integration"] = "zha"
            panel["blueprints"][key] = ["zha"]
            check_blueprint_inputs(key, inputs, [panel, valve])
            self.assertIn("panel blueprint.input.group.panel candidate mqtt", log.getvalue())
            self.assertEqual(panel["blueprints"][key], ["zha"])
            # A templated alternative cannot establish an explicit exclusion.
            panel["blueprints"][key] = ["zha", "mqtt"]
            options[1]["model_id"] = "{{ dynamic_model }}"
            check_blueprint_inputs(key, inputs, [panel])
            self.assertIn("panel blueprint.input.group.panel uncertain", log.getvalue())
            options[1]["model_id"] = "PANEL"
        valve["blueprints"][key] = ["mqtt"]
        with self.assertRaisesRegex(ValueError, f"{key}/valve.*group.valve.*mqtt"):
            check_blueprint_inputs(key, inputs, [panel, valve])
        self.assert_diagnostic("WARNING: demo/valve blueprint.input.group.valve candidate zha")

    def test_unrelated_selector_cannot_mask_conflict(self):
        """Limit incomplete evidence to the model and platform it could describe."""
        key = "demo"
        panel, _ = self.selector_devices()
        panel["blueprints"][key] = ["mqtt"]
        # Neither a different manufacturer nor a ZHA-only wildcard can admit MQTT.
        for other in ({"integration": "zha", "manufacturer": "OTHER"},
                      {"integration": "mqtt", "manufacturer": "OTHER"},
                      {"integration": "zha"}, {"integration": "mqtt", "model_id": "OTHER"},
                      {"model": "VALVE"}):
            inputs = {
                "panel": {"selector": {"device": {"filter": {"integration": "zha", "model": "PANEL"}}}},
                "other": {"selector": {"device": {"filter": other}}},
            }
            with self.subTest(other=other), self.assertRaisesRegex(ValueError, "panel.*panel.*mqtt"):
                check_blueprint_inputs(key, inputs, [panel])
        self.assert_diagnostic("WARNING: demo/panel blueprint.input.panel candidate zha")

    def test_custom_selector_predicates(self):
        """Match custom model fields, including AND predicates and alternate rules."""
        key = "demo"
        panel, _ = self.selector_devices()
        mqtt = {"integration": "mqtt", "model": "Zigbee thermostat panel", "model_id": "PANEL"}
        inputs = {"panel": {"selector": {"device": {"filter": [
            {"integration": "zha", "model": "PANEL"}, mqtt,
        ]}}}}
        # The MQTT rule may identify a panel by model alone, or require both fields.
        rule = next(r for r in panel["match_rules"] if r["integration"] == "mqtt")
        rule["predicates"] = {"manufacturer": "SONOFF", "model": mqtt["model"]}
        with patch("sys.stderr", new_callable=StringIO) as log:
            check_blueprint_inputs(key, inputs, [panel])
            self.assertEqual(log.getvalue(), "")
            rule["predicates"]["model_id"] = mqtt["model_id"]
            mqtt["model"] = "Different"
            with self.assertRaisesRegex(ValueError, "excludes.*mqtt"):
                check_blueprint_inputs(key, inputs, [panel])
            del mqtt["model"]
            check_blueprint_inputs(key, inputs, [panel])
            self.assertIn("panel uncertain", log.getvalue())
            panel["match_rules"].append(dict(rule, id="alternate", predicates={
                "manufacturer": "SONOFF", "model_id": mqtt["model_id"],
            }))
            log.truncate(0)
            log.seek(0)
            check_blueprint_inputs(key, inputs, [panel])
            self.assertEqual(log.getvalue(), "")

    def test_blueprint_matrix(self):
        """Check shared resources and per-device platforms in the source catalog."""
        doc = build_catalog({}, {})
        # Shared IDs must appear once per YAML file, regardless of the number of devices.
        authored = (REPO_ROOT / "blueprints").rglob("*.yaml")
        self.assertCountEqual(doc["blueprints"], (path.stem for path in authored))
        devices = load_yaml(REPO_ROOT / "devices" / "catalog.yaml")
        links = {d["id"]: d["blueprints"] for d in doc["devices"]}
        self.assertCountEqual((d["id"] for d in doc["devices"]), devices)
        for device_id, device in devices.items():
            # The generator normalizes platform order.
            expected = device.get("blueprints", {})
            self.assertIsInstance(links[device_id], dict, device_id)
            self.assertEqual(links[device_id].keys(), expected.keys(), device_id)
            for blueprint_id, platforms in expected.items():
                self.assertCountEqual(links[device_id][blueprint_id], platforms, f"{device_id}/{blueprint_id}")

    def test_fork_catalog_v3_uses_resolved_links(self):
        """Use a pushed fork/ref for first-party files and preserve a pinned Quirk origin."""
        origin = "https://raw.githubusercontent.com/fork/zha/" + "1" * 40 + "/quirk.py"
        def quirk(_key, source, _models, *, include_url):
            """Return a pinned, already reviewed script for a compiler fixture."""
            assert include_url
            return {"version": source["version"], "download_url": origin}, self.script.replace(b"Test model", _key.encode())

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
        images = {item["image"] for item in doc["devices"] if "image" in item}
        self.assertEqual(verify.call_count, len(authored) + len(local) + len(images))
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
            self.assert_diagnostic(f"WARNING: {key}: latest release not refreshed (offline)")
            self.assertIsNone(doc["dashboard"][key]["download_url"])

    def test_preview_links_follow_master_and_production_copies_files(self):
        """Preview uses branch links. Production serves fixed Pages copies of the same files."""
        sha = "a" * 40
        pages = "https://owner.github.io/fork"

        def quirk(_key, source, _models, *, include_url):
            """Return a local stand-in so the compiler does not contact GitHub."""
            assert include_url
            return {"version": source["version"], "download_url": "https://example.invalid/quirk.py"}, self.script.replace(b"Test model", _key.encode())

        with patch("generate_catalog.resolve_quirk", side_effect=quirk), patch(
            "generate_catalog.verify_remote_file",
        ) as verify, patch("catalog_sources.github_api", side_effect=OSError("offline")):
            preview, preview_blobs = build_from_sources(
                {}, repository="example/fork", ref=sha, link_ref="master", publish=True,
            )
            hosted, hosted_blobs = build_from_sources(
                {}, repository="example/fork", ref=sha, pages=pages, publish=True, host_on_pages=True,
            )
        checked = [call.args[0] for call in verify.call_args_list]
        devices = load_yaml(REPO_ROOT / "devices/catalog.yaml")
        images = {key: "devices/" + d["image"] for key, d in devices.items() if "image" in d}
        for catalog, base in ((hosted, pages), (preview, "https://raw.githubusercontent.com/example/fork/master/extensions")):
            self.assertEqual(
                {d["id"]: d["image"] for d in catalog["devices"] if "image" in d},
                {key: f"{base}/{path}" for key, path in images.items()},
            )
        self.assertEqual({p for p in hosted_blobs if p.startswith("devices/")}, set(images.values()))
        for path in set(images.values()):
            self.assertEqual(hosted_blobs[path], (REPO_ROOT / path).read_bytes())
        self.assertFalse(any(path.startswith("devices/") for path in preview_blobs))
        # Verify every declared path in both runs, even when a category is empty.
        _, local, upstream = catalog_groups()
        paths = set(images.values())
        paths.update(f"blueprints/automation/sonoff/{key}.yaml" for key in hosted["blueprints"])
        paths.update(f"dashboard/sonoff/{card_asset(key, source)}" for key, source in local.items())
        self.assertCountEqual(checked, [f"https://raw.githubusercontent.com/example/fork/{sha}/extensions/{path}"
                                        for path in paths] * 2)
        self.assertFalse(any(path.startswith(("blueprints/", "dashboard/")) for path in preview_blobs))
        for key in upstream:
            self.assert_diagnostic(f"WARNING: {key}: latest release not refreshed (offline)")
        for key, entry in preview["blueprints"].items():
            self.assertEqual(
                entry["import_url"],
                f"https://github.com/example/fork/blob/master/extensions/blueprints/automation/sonoff/{key}.yaml",
            )
            self.assertNotIn(sha, entry["import_url"])
        for key in local:
            url = preview["dashboard"][key]["download_url"]
            self.assertIn("/master/extensions/dashboard/sonoff/", url)
            self.assertNotIn(sha, url)
        for entry in preview["quirks"].values():
            self.assertEqual(entry["download_url"], "https://example.invalid/quirk.py")
        for key, entry in hosted["blueprints"].items():
            relative = f"blueprints/automation/sonoff/{key}.yaml"
            self.assertEqual(entry["import_url"], f"{pages}/{relative}")
            self.assertIn(relative, hosted_blobs)
        for key, source in local.items():
            relative = f"dashboard/sonoff/{card_asset(key, source)}"
            self.assertEqual(hosted["dashboard"][key]["download_url"], f"{pages}/{relative}")
            self.assertIn(relative, hosted_blobs)
        for key, entry in hosted["quirks"].items():
            relative = f"quirks/{key}/quirk.py"
            self.assertEqual(entry["download_url"], f"{pages}/{relative}")
            self.assertEqual(hosted_blobs[relative], self.script.replace(b"Test model", key.encode()))

    def test_pushed_repository_resolves_links_and_keeps_digest(self):
        """A pushed ref supplies install links; Pages and fork Quirks share one digest."""
        self.check_pushed_sources(REPO_ROOT)

    def test_pushed_resource_failures(self):
        """Verify missing and changed upstream files using a complete fictional catalog."""
        # Patch both roots because blueprint paths are resolved independently.
        self.enterContext(patch("generate_catalog.REPO_ROOT", FIXTURE_ROOT))
        self.enterContext(patch("generate_catalog.BLUEPRINTS_ROOT", FIXTURE_ROOT / "blueprints"))
        self.check_pushed_sources(FIXTURE_ROOT, check_failures=True)

    def check_pushed_sources(self, root, *, check_failures=False):
        """Check resolved URLs and digests for each resource in the supplied catalog."""
        # Simulate GitHub responses for precisely the pins declared by this source.
        quirks, local, upstream = catalog_groups(root)
        devices = load_devices(root / "devices/catalog.yaml")
        responses = {}
        scripts = {}
        for key, source in quirks.items():
            repo, commit = source["repository"], source["commit"]
            # Several files can be pinned at different commits on the same PR or branch.
            if "pr" in source:
                route = f"repos/{repo}/pulls/{source['pr']}"
                responses.setdefault(route, {"head": {"sha": commit, "repo": {"full_name": repo}}})
                responses.setdefault(f"{route}/commits?per_page=100&page=1", []).append({"sha": commit})
            else:
                route = f"repos/{repo}/branches/{quote(source['branch'], safe='')}"
                tip = responses.setdefault(route, {"commit": {"sha": commit}})["commit"]["sha"]
                if tip != commit:
                    responses[f"repos/{repo}/compare/{commit}...{tip}"] = {"status": "ahead"}
            # Match the complete URL so forks can use the same source path.
            url = f"https://raw.githubusercontent.com/{repo}/{commit}/{source['file']}"
            scripts[url] = "".join(
                f'QuirkBuilder("{rule["predicates"]["manufacturer"]}", "{rule["predicates"]["model"]}")\n'
                for device in devices if key in device["quirks"]
                for rule in device["match_rules"] if rule["integration"] == "zha"
            ).encode()
        files = {
            path.relative_to(root).as_posix(): path.read_bytes()
            for path in (root / "blueprints").rglob("*.yaml")
        }
        for path in (root / "devices/images").glob("*.png"):
            files[path.relative_to(root).as_posix()] = path.read_bytes()
        for key, source in local.items():
            relative = f"dashboard/sonoff/{card_asset(key, source)}"
            files[relative] = (root / relative).read_bytes()

        def api(route, payload=True):
            """Answer Quirk ancestry and each curated card Release without GitHub."""
            if route.endswith("/releases/latest"):
                if not payload:
                    raise OSError("rate limited")
                repo = route.split("repos/", 1)[1].split("/releases/", 1)[0]
                assets = {card_asset(k, v) for k, v in upstream.items() if v["repository"] == repo}
                return {"id": 9, "tag_name": "v1.2.3", "draft": False, "prerelease": False, "assets": [
                    {"name": asset, "browser_download_url": f"https://github.com/{repo}/releases/download/v1.2.3/{asset}",
                     "size": 128} for asset in assets
                ]}
            return responses[route]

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
            if url in scripts:
                return scripts[url]
            raise OSError("missing " + url)

        def build(previous=None, pages=None, *, publish=False, host_on_pages=False, **download_args):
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
                    host_on_pages=host_on_pages,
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
                f"https://raw.githubusercontent.com/{source['repository']}/{source['commit']}/{source['file']}",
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
        pages_base = "https://owner.github.io/fork"
        pages = build(pages=pages_base, publish=True, host_on_pages=True)
        for key in quirks:
            self.assertEqual(pages["quirks"][key]["download_url"], f"{pages_base}/quirks/{key}/quirk.py")
            self.assertNotIn("sha256", pages["quirks"][key])
        for key in pages["blueprints"]:
            self.assertEqual(
                pages["blueprints"][key]["import_url"],
                f"{pages_base}/blueprints/automation/sonoff/{key}.yaml",
            )
        for key, source in local.items():
            self.assertEqual(
                pages["dashboard"][key]["download_url"],
                f"{pages_base}/dashboard/sonoff/{card_asset(key, source)}",
            )
        fallback = build(previous=doc, release=None, publish=True)
        for key in upstream:
            self.assert_diagnostic(f"WARNING: {key}: latest release not refreshed (rate limited)")
            self.assertEqual(fallback["dashboard"][key]["download_url"], doc["dashboard"][key]["download_url"])
        if not check_failures:
            return
        # Missing-file tests need both resource types, irrespective of the working tree.
        sample = "dashboard/sonoff/local-card.js"
        sample_blueprint = "blueprints/automation/sonoff/fixture_link.yaml"
        self.assertTrue(build(missing={sample})["dashboard"]["local-card"]["download_url"].endswith("/" + sample))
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
                self.assert_cli_error(f"could not read published file {root / sample}: missing", main)
            self.assertEqual(output.read_text(encoding="utf-8"), "keep\n")

    def test_remote_file_missing_or_different_fails(self):
        """Reject missing files and a remote branch whose content differs from the working tree."""
        path = FIXTURE_ROOT / "dashboard/sonoff/local-card.js"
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
            with self.assertRaisesRegex(ValueError, "invalid Quirk source or device reference"):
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
        self.assert_diagnostic("WARNING: test: latest release not refreshed (missing or invalid asset test.js)")
        self.assert_diagnostic("WARNING: test: latest release not refreshed (rate limited)")
        self.assertEqual(retained["release"]["url"], url)
        self.assertEqual(retained["version"], "1.2.0")

    def test_local_card_version_comes_from_the_catalog(self):
        """A first-party card takes its SemVer from the dashboard catalog, not the JavaScript file."""
        local = {
            key: source
            for key, source in load_cards(REPO_ROOT / "dashboard/catalog.yaml").items()
            if "repository" not in source
        }
        for key, source in local.items():
            self.assertNotIn("license", source)
            self.assertRegex(source["version"], r"^[0-9]+\.[0-9]+\.[0-9]+$")
            self.assertEqual(resolve_card(key, source, {}, REPO_ROOT)["version"], source["version"])
            script = REPO_ROOT / "dashboard/sonoff" / source.get("asset", f"{key}.js")
            self.assertFalse(script.read_bytes().startswith(b"// sonoff_version:"))
        key = "fixture-card"
        with TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "dashboard/sonoff" / "custom.js"
            path.parent.mkdir(parents=True)
            path.write_bytes(b"// sonoff_version: 9.9.9\nexport {};\n")
            declared = {"asset": "custom.js", "title": "Fixture", "integrations": ["zha"]}
            with self.assertRaisesRegex(ValueError, "SemVer"):
                resolve_card(key, declared, {}, root)
            declared["version"] = "v1"
            with self.assertRaisesRegex(ValueError, "SemVer"):
                resolve_card(key, declared, {}, root)
            declared["version"] = "2.0.0"
            self.assertEqual(resolve_card(key, declared, {}, root)["version"], "2.0.0")

    def test_grouped_manifest_rejects_duplicate_card_ids(self):
        """Dashboard IDs are unique across both authoring groups."""
        with TemporaryDirectory() as directory:
            path = Path(directory) / "catalog.yaml"
            path.write_text("upstream: {duplicate: {repository: owner/card}}\nsonoff: {duplicate: {}}\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "duplicate card"):
                load_cards(path)

    def test_stage_leaves_live_backup_to_deployment(self):
        """Acceptance must not guess which live files will exist when the tag deploys."""
        relative = "quirks/sonoff.test/quirk.py"
        second_raw = self.script + b"# new\n"
        old = {"quirks": {"sonoff.test": {"version": "1.0.0"}}}
        current = {"quirks": {"sonoff.test": {"version": "1.1.0"}}}
        with TemporaryDirectory() as directory:
            root = Path(directory)
            with patch("generate_catalog.download") as download:
                stage_quirks(root, "https://example.com", old, current, {relative: second_raw})
                self.assertEqual((root / relative).read_bytes(), second_raw)
                download.assert_not_called()
                self.assertTrue((root / "catalog.previous.json").is_file())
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
            "devices": [{"quirks": ["sonoff.demo"]}],
        }).encode()
        with patch("generate_catalog.download", return_value=published):
            document, legacy = read_baseline(None, "https://example.com/catalog.json", False)
            self.assertEqual(document["schema_version"], 1)
            self.assertEqual(document["devices"][0]["quirks"], ["sonoff.demo"])
            self.assertNotIn("revision", document)
            self.assertTrue(legacy)

    def test_preview_acceptance_restores_previous_catalog(self):
        """Round-trip a changed preview without copying extension files or altering production."""
        from merge_pages import merge, rollback

        previous = {"schema_version": 1, "devices": [{"id": "old"}]}
        current = {"schema_version": 1, "devices": [{"id": "new"}]}
        base = "https://example.org/project"
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source, public = root / "snapshot", root / "restored"
            source.mkdir()
            args = ["generate_catalog", "--repository", "owner/repo", "--ref", "a" * 40,
                    "--link-ref", "master", "--published-url", base + "/preview/catalog.json",
                    "--output", str(source / "catalog.json"), "--initialize", "--acceptance"]
            with patch.object(sys, "argv", args), patch("generate_catalog.read_baseline", return_value=(previous, False)), \
                    patch("generate_catalog.build_from_sources", return_value=(current, {})):
                self.assertEqual(main(), 0)
            self.assertEqual(json.loads((source / "catalog.json").read_bytes()), current)
            with patch("merge_pages.preserve_prefix", side_effect=[
                {"catalog.json": b'{"schema_version":1}'}, {"catalog.json": json.dumps(previous).encode()},
            ]):
                merge(update="preview", source=source, destination=root / "deploy",
                      production_url=base + "/catalog.json", preview_url=base + "/preview/catalog.json")
                self.assertFalse((root / "deploy/preview/catalog.previous.json").exists())
                rollback(update="preview", source=source, destination=public,
                         production_url=base + "/catalog.json", preview_url=base + "/preview/catalog.json")
            self.assertEqual((public / "catalog.json").read_bytes(), b'{"schema_version":1}')
            self.assertEqual(json.loads((public / "preview/catalog.json").read_bytes()), previous)
            self.assertEqual(list((public / "preview").iterdir()), [public / "preview/catalog.json"])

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
                self.assert_cli_error("rollback snapshot must differ from the current snapshot", main)
                stage.assert_not_called()
                self.assertEqual(output.read_bytes(), kept)

    def test_missing_published_quirk_is_staged_again(self):
        """Republish when the catalog JSON matches but its quirk file is gone."""
        url = "https://example.com/catalog.json"
        relative = "quirks/demo-quirk/quirk.py"
        missing = HTTPError(f"https://example.com/{relative}", 404, "missing", hdrs=None, fp=None)
        self.addCleanup(missing.close)
        catalog = {
            "schema_version": 1, "devices": [],
            "quirks": {"demo-quirk": {
                "version": "1.0.0", "download_url": f"https://example.com/{relative}",
            }},
        }
        with TemporaryDirectory() as directory:
            root = Path(directory)
            output = root / "catalog.json"
            flag = root / "github.out"
            args = [
                "generate_catalog", "--repository", "owner/repo", "--output", str(output),
                "--published-url", url, "--host-on-pages",
            ]
            with patch.object(sys, "argv", args), patch.dict(os.environ, {"GITHUB_OUTPUT": str(flag)}), patch(
                "generate_catalog.read_baseline", return_value=(catalog, False),
            ), patch("generate_catalog.build_from_sources", return_value=(catalog, {relative: b"print('demo')\n"})), patch(
                "generate_catalog.validate_catalog",
            ), patch("generate_catalog.download", side_effect=missing) as download:
                self.assertEqual(main(), 0)
            download.assert_called_once_with(missing.url)
            self.assertTrue(missing.closed)
            self.assertEqual((root / relative).read_bytes(), b"print('demo')\n")
            self.assertIn("changed=true", flag.read_text(encoding="utf-8"))

    def test_present_published_quirks_are_not_republished(self):
        """Leave Pages alone when the same quirk file is still being served."""
        url = "https://example.com/catalog.json"
        relative = "quirks/demo-quirk/1.0.0/quirk.py"
        catalog = {
            "schema_version": 1, "devices": [],
            "quirks": {"demo-quirk": {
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
            ), patch("generate_catalog.build_from_sources", return_value=(catalog, {relative: b"print('demo')\n"})), patch(
                "generate_catalog.download", return_value=b"print('demo')\n"), patch(
                "generate_catalog.stage_quirks",
            ) as stage:
                self.assertEqual(main(), 0)
            stage.assert_not_called()
            self.assertFalse((root / relative).exists())
            self.assertIn("changed=false", flag.read_text(encoding="utf-8"))

