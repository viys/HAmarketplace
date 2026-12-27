"""Exercise native HA Dashboard resources and the Hub installation journal."""

import asyncio
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.components.lovelace.resources import ResourceStorageCollection, ResourceYAMLCollection
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from custom_components.sonoff_device_hub.cards.card_asset import (
    CardError, asset_url, fetch_release, owned_file, resolve_candidate, write_asset,
)
from custom_components.sonoff_device_hub.cards.dashboard_cards import DashboardCards


RAW = b"export {};"
NEXT = b"export const version = 2;"
FIRST = {"tag": "v1", "sha256": sha256(RAW).hexdigest(), "asset": "test-card.js", "sequence": 1, "withdrawn": False}
SECOND = {**FIRST, "tag": "v2", "sha256": sha256(NEXT).hexdigest(), "sequence": 2}
CARD = {
    "id": "test-card", "element": "test-card", "title": "Test card", "author": "Test",
    "repository": "owner/test-card", "source": "github_release", "asset": "test-card.js",
    "blocked_tags": [], "blocked_sha256": [],
}


def _candidate(raw: bytes, tag: str, asset: str = "test-card.js") -> dict:
    return {
        "tag": tag, "sha256": sha256(raw).hexdigest(), "asset": asset,
        "raw": raw, "sequence": 1, "withdrawn": False,
    }


class DashboardInstallationTests(unittest.IsolatedAsyncioTestCase):
    """Use a temporary HA configuration and its actual storage and YAML classes."""

    async def asyncSetUp(self):
        """Prepare native HA resources and isolate dependencies outside Lovelace."""
        self.path = self.enterContext(TemporaryDirectory())
        self.hass = HomeAssistant(self.path)
        self.hass.http = SimpleNamespace(async_register_static_paths=AsyncMock())
        self.default = SimpleNamespace(async_load=AsyncMock(return_value={}))
        self.collection = ResourceStorageCollection(self.hass, self.default)
        self.hass.data[LOVELACE_DATA] = SimpleNamespace(resources=self.collection, resource_mode="storage")
        self.cards = DashboardCards(self.hass)
        await self.cards.async_load()
        self.resolve_live = self.enterContext(patch(
            "custom_components.sonoff_device_hub.cards.dashboard_cards.resolve_candidate",
            new_callable=AsyncMock,
        ))
        self.resolve_live.return_value = _candidate(RAW, "v1")
        self.resolve = AsyncMock(return_value=CARD)

    async def test_package_install_and_reinstall(self):
        """Use a new content URL for changed private bytes of the same version."""
        from custom_components.sonoff_device_hub.cards.dashboard_cards import card_selection
        from custom_components.sonoff_device_hub.catalog.local_package import Package
        # Exercise the real resolver with a disabled HTTP client.
        self.resolve_live.side_effect = resolve_candidate
        for group, raw in (("sonoff", RAW), ("upstream", NEXT)):
            key = f"dashboard/{group}/test-card.js"
            digest = sha256(raw).hexdigest()
            package = Package(digest, b"", {}, {key: raw}, {key: digest})
            card = {**CARD, "package": package, "download_url": key, "version": "1.0.0"}
            with patch("custom_components.sonoff_device_hub.cards.card_asset.ClientSession", side_effect=AssertionError):
                await self.cards.async_change(CARD["id"], AsyncMock(return_value=card), selection=card_selection(card))
            row, = self.collection.async_items()
            self.assertIn(digest, row["url"])
            self.assertEqual(owned_file(self.cards.root, row["url"]).read_bytes(), raw)
            self.assertFalse((await self.cards.async_list([card]))[0]["update_available"])

    async def test_shared_installation_update_and_remove(self):
        """Register once, preserve one resource through update, then uninstall."""
        await asyncio.gather(*(self.cards.async_change(
            CARD["id"], self.resolve, digest=FIRST["sha256"],
        ) for _ in range(2)))
        first_resource, = self.collection.async_items()
        list_fetches = self.resolve_live.await_count
        first_cards = await self.cards.async_list([CARD])
        self.assertEqual(first_cards, await self.cards.async_list([CARD]))
        # Listing uses catalog + journal only; tip download stays on Install/Update.
        self.assertEqual(self.resolve_live.await_count, list_fetches)
        self.assertEqual(first_cards[0]["installed_tag"], "v1")
        self.assertIsNone(first_cards[0]["candidate_digest"])
        self.resolve_live.return_value = _candidate(NEXT, "v2")
        await self.cards.async_change(CARD["id"], self.resolve, digest=SECOND["sha256"])
        updated, = self.collection.async_items()
        self.assertEqual(first_resource["id"], updated["id"])
        self.assertEqual(updated["url"], asset_url(CARD["id"], SECOND))
        await self.cards.async_change(CARD["id"], AsyncMock(return_value=None), remove=True)
        self.assertEqual(self.collection.async_items(), [])
        self.assertEqual(await self.cards.async_list([], installed_only=True), [])

    async def test_update_recovers_previous_storage_resource(self):
        """After an interrupted update, reload the journal and preserve the old module."""
        await self.cards.async_change(CARD["id"], self.resolve, digest=FIRST["sha256"])
        self.resolve_live.return_value = _candidate(NEXT, "v2")
        with patch.object(self.collection, "async_update_item", side_effect=HomeAssistantError):
            with self.assertRaises(HomeAssistantError):
                await self.cards.async_change(CARD["id"], self.resolve, digest=SECOND["sha256"])
        recovered_collection = ResourceStorageCollection(self.hass, self.default)
        self.hass.data[LOVELACE_DATA].resources = recovered_collection
        recovered = DashboardCards(self.hass)
        await recovered.async_load()
        self.resolve_live.return_value = _candidate(NEXT, "v2")
        status, = await recovered.async_list([CARD])
        self.assertEqual(status["installed_tag"], "v1")
        row, = recovered_collection.async_items()
        self.assertEqual(row["url"], asset_url(CARD["id"], FIRST))

    async def test_release_url_fills_missing_repository(self):
        """A third-party catalog entry names its repository from the Release URL."""
        card = {
            "id": "test-valve-card", "title": "TEST-VALVE Weekly Schedule",
            "element": "test-valve-card", "source": "github_release", "version": "1.0.0",
            "download_url": (
                "https://github.com/example/test-valve-card/releases/download/"
                "v1.0.0/test-valve-card.js"
            ),
        }
        status, = await self.cards.async_list([card])
        self.assertEqual(status["repository"], "example/test-valve-card")
        hosted = {**card, "download_url": "https://example.com/dashboard/sonoff/card.js", "source": "extensions"}
        first_party, = await self.cards.async_list([hosted])
        self.assertEqual(first_party["repository"], "")
        self.assertEqual(first_party["description"], "")
        described, = await self.cards.async_list([{**hosted, "description": "Show <b>plain</b> text."}])
        self.assertEqual(described["description"], "Show <b>plain</b> text.")

    async def test_catalog_release_update_uses_confirmed_entry(self):
        """Version and selection come from one snapshot; unavailable metadata keeps the install."""
        def release(version: str, release_id: int) -> dict:
            """Construct the generated metadata for this card's chosen tag."""
            tag = f"v{version}"
            return {**CARD, "version": version, "release": {
                "id": release_id, "tag": tag,
                "url": f"https://github.com/{CARD['repository']}/releases/download/{tag}/{CARD['asset']}",
            }}

        first, next_release = release("1.0.0", 1), release("1.1.0", 2)
        display, = await self.cards.async_list([first])
        self.resolve_live.return_value = _candidate(RAW, "v1.0.0")
        await self.cards.async_change(CARD["id"], AsyncMock(return_value=first), selection=display["candidate_key"])
        display, = await self.cards.async_list([next_release])
        self.assertTrue(display["update_available"])
        self.assertEqual(display["candidate_tag"], "v1.1.0")
        self.resolve_live.reset_mock()
        with self.assertRaisesRegex(CardError, "card_selection_changed"):
            await self.cards.async_change(
                CARD["id"], AsyncMock(return_value=release("1.2.0", 3)), selection=display["candidate_key"],
            )
        self.resolve_live.assert_not_awaited()
        self.resolve_live.side_effect = CardError("card_download_failed")
        with self.assertRaisesRegex(CardError, "card_download_failed"):
            await self.cards.async_change(CARD["id"], AsyncMock(return_value=next_release), selection=display["candidate_key"])
        item, = await self.cards.async_list([next_release])
        self.assertEqual(item["installed_version"], "1.0.0")

    async def test_yaml_update_recovers_from_failed_or_interrupted_write(self):
        """Keep the registered module usable and allow staging the same update again."""
        rows = []
        self.hass.data[LOVELACE_DATA] = SimpleNamespace(
            resources=ResourceYAMLCollection(rows), resource_mode="yaml",
        )
        first = await self.cards.async_change(CARD["id"], self.resolve, digest=FIRST["sha256"])
        rows.append({"type": "module", "url": first["resource_url"]})
        installed, = await self.cards.async_list([CARD])
        previous = self.cards.items[CARD["id"]]
        self.resolve_live.return_value = _candidate(NEXT, "v2")
        with patch(
            "custom_components.sonoff_device_hub.cards.dashboard_cards.write_asset",
            side_effect=OSError("disk full"),
        ), self.assertRaisesRegex(OSError, "disk full"):
            await self.cards.async_change(CARD["id"], self.resolve, digest=SECOND["sha256"])
        self.assertEqual(self.cards.items[CARD["id"]], previous)

        # Simulate a restart with a saved journal but no staged file.
        staged = await self.cards.async_change(CARD["id"], self.resolve, digest=SECOND["sha256"])
        waiting, = await self.cards.async_list([CARD])
        self.assertEqual(waiting["state"], "yaml_pending")
        owned_file(self.cards.root, staged["resource_url"]).unlink()
        reloaded = DashboardCards(self.hass)
        await reloaded.async_load()
        recovered, = await reloaded.async_list([CARD])
        self.assertEqual(recovered, installed)
        self.assertEqual(owned_file(self.cards.root, rows[0]["url"]).read_bytes(), RAW)
        retry = await reloaded.async_change(CARD["id"], self.resolve, digest=SECOND["sha256"])
        self.assertEqual(retry["state"], "yaml_pending")
        self.assertEqual(retry["resource_url"], staged["resource_url"])

    async def test_yaml_registration_switch_and_remove(self):
        """Wait until users register, replace and remove the YAML resource."""
        rows = []
        self.hass.data[LOVELACE_DATA] = SimpleNamespace(
            resources=ResourceYAMLCollection(rows), resource_mode="yaml",
        )
        first = await self.cards.async_change(CARD["id"], self.resolve, digest=FIRST["sha256"])
        self.assertEqual(first["state"], "yaml_pending")
        rows.append({"type": "module", "url": first["resource_url"]})
        installed, = await self.cards.async_list([CARD])
        self.assertEqual(installed["state"], "installed")
        self.resolve_live.return_value = _candidate(NEXT, "v2")
        next_status = await self.cards.async_change(CARD["id"], self.resolve, digest=SECOND["sha256"])
        rows[:] = [{"type": "module", "url": next_status["resource_url"]}]
        updated, = await self.cards.async_list([CARD])
        self.assertEqual(updated["installed_tag"], "v2")
        staged = await self.cards.async_change(CARD["id"], self.resolve, remove=True)
        self.assertEqual(staged["state"], "yaml_pending")
        rows.clear()
        self.assertEqual(await self.cards.async_list([], installed_only=True), [])

    async def test_external_install_has_no_duplicate(self):
        """Leave an existing Marketplace resource and its ownership alone."""
        await self.collection.async_create_item({"res_type": "module", "url": "/local/community/test-card/test-card.js?v=1"})
        item, = await self.cards.async_list([CARD])
        self.assertEqual(item["state"], "external")
        with self.assertRaisesRegex(CardError, "card_ownership_conflict"):
            await self.cards.async_change(CARD["id"], self.resolve, digest=FIRST["sha256"])

    async def test_orphan_hub_resource_is_reclaimed(self):
        """Reclaim Hub card URLs after the ownership journal was cleared."""
        url = f"/sonoff_device_hub_cards/test-card/{FIRST['sha256']}/test-card.js"
        await self.collection.async_create_item({"res_type": "module", "url": url})
        await self.hass.async_add_executor_job(write_asset, self.cards.root, url, FIRST, RAW)
        self.assertEqual(self.cards.items, {})
        item, = await self.cards.async_list([CARD])
        self.assertEqual(item["state"], "installed")
        self.assertTrue(item["owned"])
        self.assertEqual(item["source"], "github_release")
        self.assertIn(CARD["id"], self.cards.items)
        await self.cards.async_change(CARD["id"], AsyncMock(return_value=None), remove=True)
        self.assertEqual(self.collection.async_items(), [])
        self.assertEqual(self.cards.items, {})

    async def test_resource_edited_by_user_remains_intact(self):
        """An HA resource with a changed URL can no longer be mutated by Hub."""
        await self.cards.async_change(CARD["id"], self.resolve, digest=FIRST["sha256"])
        row, = self.collection.async_items()
        custom_url = "/local/user-managed.js"
        await self.collection.async_update_item(row["id"], {"url": custom_url})
        item, = await self.cards.async_list([CARD])
        self.assertEqual(item["state"], "conflict")
        with self.assertRaisesRegex(CardError, "card_ownership_conflict"):
            await self.cards.async_change(CARD["id"], self.resolve, remove=True)
        self.assertEqual(self.collection.async_items()[0]["url"], custom_url)

    async def test_blocked_digest_marks_withdrawn(self):
        """Catalog blocklists mark an installed digest without removing the resource."""
        await self.cards.async_change(CARD["id"], self.resolve, digest=FIRST["sha256"])
        blocked = {**CARD, "blocked_sha256": [FIRST["sha256"]]}
        item, = await self.cards.async_list([blocked], installed_only=True)
        self.assertTrue(item["withdrawn"])
        self.assertIsNone(item["candidate_digest"])
        await self.cards.async_change(CARD["id"], AsyncMock(return_value=None), remove=True)
        self.assertEqual(self.collection.async_items(), [])

    async def test_install_without_prefetch_digest(self):
        """Install resolves the live tip when the list did not prefetch sha256."""
        status = await self.cards.async_change(CARD["id"], self.resolve, digest=None)
        self.assertEqual(status["installed_tag"], "v1")
        self.assertEqual(status["state"], "installed")
        listed, = await self.cards.async_list([CARD])
        self.assertIsNone(listed["candidate_digest"])
        self.assertEqual(listed["installed_tag"], "v1")


class DashboardSourceTests(unittest.IsolatedAsyncioTestCase):
    """Test tip download routes without contacting repositories."""

    async def test_v3_module_uses_the_announced_url(self):
        """Fetch the flat asset path. The catalog version is not read from the file."""
        url = "https://raw.githubusercontent.com/fork/extensions/dev/dashboard/sonoff/test-card.js"
        raw = b"export {};"

        async def chunks(_limit):
            """Stream the example module in one chunk."""
            yield raw

        response = SimpleNamespace(status=200, content_length=len(raw), headers={},
                                   content=SimpleNamespace(iter_chunked=chunks))
        with patch("custom_components.sonoff_device_hub.cards.card_asset.ClientSession") as constructor:
            session = constructor.return_value.__aenter__.return_value
            session.get = MagicMock()
            session.get.return_value.__aenter__.return_value = response
            card = {"id": "test-card", "source": "extensions", "version": "1.0.0", "download_url": url}
            self.assertEqual((await resolve_candidate(card))["raw"], raw)
            session.get.assert_called_once_with(url, allow_redirects=False)
            mirrored = "https://raw.githubusercontent.com/fork/extensions/master/dashboard/sonoff/test-card.js"
            self.assertEqual((await resolve_candidate({**card, "download_url": mirrored, "version": "2.0.0"}))["raw"], raw)

    async def test_download_routes_and_digest(self):
        """Read from latest Release and the Extensions tip asset path."""
        async def chunks(_limit):
            yield RAW

        response = SimpleNamespace(status=200, content_length=len(RAW), headers={},
                                   content=SimpleNamespace(iter_chunked=chunks))
        with patch("custom_components.sonoff_device_hub.cards.card_asset.ClientSession") as constructor:
            session = constructor.return_value.__aenter__.return_value
            session.get = MagicMock()
            session.get.return_value.__aenter__.return_value = response

            local_url = "https://example.com/test-card.js"
            local = {
                "id": "test-card", "source": "extensions", "version": None,
                "download_url": local_url, "asset": "test-card.js",
            }
            candidate = await resolve_candidate(local)
            self.assertEqual(candidate["sha256"], FIRST["sha256"])
            session.get.assert_called_with(local_url, allow_redirects=False)

            hop = SimpleNamespace(
                status=302, content_length=0, headers={
                    "Location": "https://github.com/owner/test-card/releases/download/v1.0.0/test-card.js",
                },
                content=SimpleNamespace(iter_chunked=chunks),
            )
            cdn = SimpleNamespace(
                status=302, content_length=0, headers={
                    "Location": "https://release-assets.githubusercontent.com/download/v1.0.0/test-card.js",
                },
                content=SimpleNamespace(iter_chunked=chunks),
            )
            body = SimpleNamespace(status=200, content_length=len(RAW), headers={},
                                   content=SimpleNamespace(iter_chunked=chunks))
            upstream = {**CARD}
            # latest → github tag URL → CDN → asset body
            session.get.return_value.__aenter__.side_effect = [hop, cdn, body]
            candidate = await resolve_candidate(upstream)
            self.assertEqual(candidate["tag"], "v1.0.0")
            self.assertEqual(candidate["sha256"], FIRST["sha256"])

            session.get.return_value.__aenter__.side_effect = None
            session.get.return_value.__aenter__.return_value = body
            self.assertEqual(await fetch_release(local, FIRST), RAW)
            with self.assertRaisesRegex(CardError, "card_digest_mismatch"):
                await fetch_release(local, SECOND)
            session.get.return_value.__aenter__.side_effect = [
                SimpleNamespace(
                    status=302, headers={"Location": "https://example.com/test-card.js"},
                    content=SimpleNamespace(iter_chunked=chunks),
                ),
            ]
            with self.assertRaisesRegex(CardError, "card_source_invalid"):
                await fetch_release(CARD, FIRST)
            session.get.side_effect = TimeoutError
            with self.assertRaisesRegex(CardError, "card_download_failed"):
                await resolve_candidate(local)
