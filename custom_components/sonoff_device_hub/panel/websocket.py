"""Strict, authenticated and read-only C1 WebSocket operations."""

import asyncio
from hashlib import sha256
from time import monotonic
from aiohttp import web
from homeassistant.components import http
from uuid import uuid4
from ..catalog.local_package import MAX_UPLOAD, check_static, parse_package
import hmac
import json
from uuid import UUID

import probatio
from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

from ..blueprints.blueprint_artifact import ArtifactError
from ..blueprints.blueprint_ha import BlueprintHAError
from ..blueprints.blueprint_journal import JournalError
from ..blueprints.blueprint_lifecycle import LifecycleError
from ..blueprints.blueprint_target import TargetError
from ..cards.card_asset import CardError
from ..runtime.const import DOMAIN
from ..runtime.events import SAFE_ERRORS
from ..quirks.quirk_config import zha_configured
from ..quirks.quirk_lifecycle import GLOBAL_DEVICE_ID
from ..quirks.quirk_preflight import QuirkPreflightError
from ..catalog.registry_schema import CatalogError
from ..runtime.runtime import API_VERSION, CAPABILITIES, OverviewSnapshot, Runtime, active_runtime

DEFAULT_LIMIT = 50
MAX_OVERVIEW_SNAPSHOTS = 8
OVERVIEW_IDLE_SECONDS = 30
_CURSOR = probatio.All(str, probatio.Match(r"^[1-9][0-9]{0,8}\.[a-f0-9]{64}\Z"))
_DEVICE = probatio.All(str, probatio.Match(r"^[a-zA-Z0-9_-]{1,64}\Z"))
_CATALOG_DEVICE = probatio.All(str, probatio.Match(r"^[a-z0-9]+(?:-[a-z0-9]+)*\Z"))
# Blueprint stem ids (remote_temperature_...) or quirk slugs (tp-wgzba-quirk).
_EXTENSION = probatio.All(
    str, probatio.Length(max=129),
    probatio.Match(
        r"^(?:[a-z0-9]+(?:_[a-z0-9]+)*|[a-z0-9]+(?:-[a-z0-9]+)*)\Z"
    ),
)
_OPERATION = probatio.All(str, probatio.Match(r"^[a-f0-9]{32}\Z"))
_CARD = probatio.All(str, probatio.Match(r"^[a-z0-9][a-z0-9-]{0,63}\Z"))
_DIGEST = probatio.All(str, probatio.Match(r"^[a-f0-9]{64}\Z"))
_BLUEPRINT_ACTION = probatio.All(str, probatio.Match(r"^(import|install|update|restore|remove)\Z"))
_QUIRK_ACTION = probatio.All(str, probatio.Match(r"^(install|update|remove)\Z"))
_QUIRK_ERRORS = {
    "local_preview", "artifact_unavailable",
    "compatibility_unknown", "incompatible_device", "invalid_operation", "invalid_plan", "journal_unavailable",
    "operation_pending", "ownership_conflict", "quirks_not_configured", "quirks_restart_required",
    "quirks_config_unavailable", "recovery_required", "target_changed",
    "unidentified_quirk", "unreviewed_code", "verification_pending", "version_conflict", "built_in_quirk_conflict",
    "custom_quirk_conflict", "no_update", "zha_not_configured",
}


def _limit(value: object) -> int:
    """Require an actual integer without bool/string coercion."""
    if type(value) is not int or not 1 <= value <= 100:
        raise probatio.Invalid("limit must be an integer from 1 to 100")
    return value


class CursorError(ValueError):
    """A stale, invalid or forged page token."""


def _page(
    runtime: Runtime, items: list[dict], msg: dict, inventory: str, catalog: str | int | None,
    *, nonce: str = "",
) -> dict:
    """Bind paged results to the view, active runtime, filter and request size."""
    limit = msg.get("limit", DEFAULT_LIMIT)
    binding = json.dumps([msg["type"], inventory, catalog, msg.get("device_id"), limit])
    if msg["type"] in {f"{DOMAIN}/list_devices", f"{DOMAIN}/get_overview"}:
        binding += f":{runtime.discovery.revision}"
    if msg["type"] == f"{DOMAIN}/get_overview":
        binding += f":{runtime.update_revision}:{runtime.inventory_revision}:{runtime.registry.source_generation}:{nonce}"
    offset = 0
    if cursor := msg.get("cursor"):
        requested, signature = cursor.split(".")
        expected = hmac.new(runtime.cursor_key, f"{binding}:{requested}".encode(), sha256).hexdigest()
        if not hmac.compare_digest(signature, expected) or int(requested) >= len(items):
            raise CursorError
        offset = int(requested)
    end = offset + limit

    # The token carries no device identifiers or user-controlled strings.
    cursor = None
    if end < len(items):
        digest = hmac.new(runtime.cursor_key, f"{binding}:{end}".encode(), sha256).hexdigest()
        cursor = f"{end}.{digest}"
    return {
        "items": items[offset:end], "next_cursor": cursor,
        "inventory_revision": inventory, "catalog_revision": catalog,
    }


async def _overview(runtime: Runtime, owner: str, msg: dict) -> dict:
    """Build the first page once and consume the same private snapshot on subsequent pages."""
    pages = runtime.overview_pages
    generation = runtime.update_revision
    if cursor := msg.get("cursor"):
        snapshot = pages.get((owner, cursor))
        if snapshot is None:
            raise CursorError
    else:
        current = runtime.registry.catalog
        inventory = runtime.inventory_revision
        view, revision = await runtime.async_view(include_updates=True, overview=True)
        if current is not runtime.registry.catalog or generation != runtime.update_revision:
            raise CursorError
        runtime.discovery.annotate(view, owner)
        # Discard internal match details before retaining a multi-page projection.
        for row in view.devices:
            row.pop("applicable_extensions", None)
        items = view.devices + view.supported
        if len(items) > msg.get("limit", DEFAULT_LIMIT) and inventory != runtime.inventory_revision:
            raise CursorError
        snapshot = OverviewSnapshot(items, view.inventory_revision, revision, uuid4().hex)

    # Validate before consuming, so an invalid request cannot retire another page.
    reply = _page(runtime, snapshot.items, msg, snapshot.inventory, snapshot.catalog, nonce=snapshot.nonce)
    if cursor:
        # Idle expiry or eviction may already have dropped this key.
        pages.pop((owner, cursor), None)
        if snapshot.expiry is not None:
            snapshot.expiry.cancel()
            snapshot.expiry = None
    if following := reply["next_cursor"]:
        # Bound abandoned loads by count and idle time. The last page retains nothing.
        if (owner, following) not in pages and len(pages) >= MAX_OVERVIEW_SNAPSHOTS:
            evicted = pages.pop(next(iter(pages)))
            if evicted.expiry is not None:
                evicted.expiry.cancel()
                evicted.expiry = None
        key = (owner, following)
        pages[key] = snapshot
        snapshot.expiry = runtime.hass.loop.call_later(
            OVERVIEW_IDLE_SECONDS, _expire_overview_page, pages, key, snapshot,
        )
    reply.update(catalog=runtime.registry.status(), update_revision=generation)
    return reply


def _expire_overview_page(
    pages: dict[tuple[str, str], OverviewSnapshot], key: tuple[str, str], snapshot: OverviewSnapshot,
) -> None:
    """Drop one idle snapshot only while that cursor still owns it."""
    if pages.get(key) is snapshot:
        pages.pop(key, None)
        snapshot.expiry = None


class DeviceImageView(http.HomeAssistantView):
    """Read one private Supported image with the same access as the panel."""

    url = "/api/sonoff_device_hub/images/{image_id}"
    name = "api:sonoff_device_hub:images"

    @http.require_admin
    async def get(self, request: web.Request, image_id: str) -> web.Response:
        """Never accept a path or a download URL from the browser."""
        hass = request.app[http.KEY_HASS]
        runtime = active_runtime(hass)
        if runtime is None:
            return web.Response(status=404)
        try:
            raw = await runtime.images.async_read(image_id)
        except CatalogError:
            raw = None
        if not raw or active_runtime(hass) is not runtime:
            return web.Response(status=404)
        return web.Response(body=raw, content_type="image/png", headers={
            "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
        })


class PackageUploadView(http.HomeAssistantView):
    """Stage one short-lived ZIP preview without executing or publishing any member."""

    url = "/api/sonoff_device_hub/package"
    name = "api:sonoff_device_hub:package"

    @http.require_admin
    async def post(self, request: web.Request) -> web.Response:
        """Stream a bounded upload and bind confirmation to the current administrator."""
        hass = request.app[http.KEY_HASS]
        runtime = active_runtime(hass)
        if runtime is None or runtime.registry.uploading:
            return web.Response(status=409)
        if not runtime.registry.developer:
            return web.Response(status=403)
        registry = runtime.registry
        registry.uploading = True
        generation = registry.source_generation
        try:
            async with asyncio.timeout(120):
                buffer = bytearray()
                async for chunk in request.content.iter_chunked(65536):
                    if len(buffer) + len(chunk) > MAX_UPLOAD:
                        return web.Response(status=413)
                    buffer.extend(chunk)
                blob = bytes(buffer)
                package = await hass.async_add_executor_job(parse_package, blob)
            if active_runtime(hass) is not runtime or generation != registry.source_generation:
                return web.Response(status=409)
            # A later upload invalidates the old token, even for the same bytes.
            token = uuid4().hex
            registry.preview = (request[http.KEY_HASS_USER].id, token, generation, monotonic() + 900, package, blob)
            asyncio.get_running_loop().call_later(900, registry.cancel_preview, token)
            return web.json_response({
                "token": token, "digest": package.digest, "built_at": package.data.get("built_at"),
                **{kind: len(package.data[kind]) for kind in ("blueprints", "quirks", "dashboard")},
            })
        except (CatalogError, TimeoutError, OSError):
            return web.Response(status=400)
        finally:
            registry.uploading = False


async def _handle(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict,
) -> None:
    """Dispatch only explicitly registered operations on the live entry."""
    runtime = active_runtime(hass)
    suffix = msg["type"].split("/", 1)[1]
    message_id = msg["id"]
    if runtime is None:
        connection.send_error(message_id, "not_ready", "Sonoff Device Hub is not ready")
        return
    if suffix == "get_status":
        reply = {
            "api_version": API_VERSION, "app_version": runtime.version,
            "readiness": "ready", "capabilities": CAPABILITIES,
        }
    elif suffix == "get_catalog_status":
        reply = runtime.registry.status()
    elif suffix == "get_catalog_source":
        registry = runtime.registry
        reply = {
            "mode": registry.mode or "bundled", "developer": registry.developer,
            "allow_install": registry.allow_install,
        }
    elif suffix == "cancel_package":
        runtime.registry.cancel_preview(msg["token"], connection.user.id)
        reply = {"success": True}
    elif suffix == "package_blueprint":
        package = runtime.registry.package
        try:
            if package is None or package.digest != msg["digest"]:
                raise CatalogError("package_expired")
            reply = {"url": await check_static(hass, package, msg["extension_id"])}
        except CatalogError as error:
            connection.send_error(message_id, str(error), "Check Home Assistant internal address and /local/")
            return
    elif suffix == "set_catalog_source":
        registry = runtime.registry
        try:
            if not registry.developer:
                raise CatalogError("invalid_source_path")
            if msg["mode"] == "package":
                if msg.get("token"):
                    await registry.async_activate(connection.user.id, msg["token"])
                else:
                    await registry.async_reuse(msg.get("digest", ""))
            elif msg["mode"] == "bundled":
                await registry.async_use_bundled()
            else:
                raise CatalogError("invalid_source_path")
        except (CatalogError, OSError) as error:
            code = str(error) if isinstance(error, CatalogError) else "cache_write"
            connection.send_error(message_id, code, "Catalog source could not be saved")
            return
        entry = hass.config_entries.async_entries(DOMAIN)[0]
        options = dict(entry.options)
        options.update(registry.source_options())
        hass.config_entries.async_update_entry(entry, options=options)
        if msg.get("token") and registry.package:
            registry.schedule_package_cleanup()
        runtime.reviewed_quirks.clear()
        if registry.package:
            await runtime.async_catalog_changed()
        reply = registry.status()
    elif suffix == "mark_extensions_seen":
        current = runtime.registry.catalog
        view, _ = await runtime.async_view()
        reply = {"seen": current is runtime.registry.catalog and await runtime.discovery.async_seen(
            view, connection.user.id, msg,
        )}
    elif suffix == "compare_extension_updates":
        # The panel asks for this each time it is shown. Re-read installed files
        # against the catalog already in memory. Do not fetch the catalog again.
        await runtime.async_refresh_extension_updates()
        # Finish any concurrent source activation before reporting the list revision.
        async with runtime.registry.mutation_lock:
            reply = {"compared": True, "update_revision": runtime.update_revision}
    elif suffix in {"list_dashboard_cards", "install_dashboard_card", "remove_dashboard_card"}:
        device_id = msg.get("device_id")
        catalog_device_id = msg.get("catalog_device_id")

        async def resolve_card():
            """Resolve from device applicability, catalog model, or full trusted catalog."""
            if suffix == "install_dashboard_card" and not runtime.registry.allow_install:
                raise CardError("local_preview")
            if catalog_device_id is not None:
                cards = await runtime.async_cards_for_catalog_device(catalog_device_id)
            else:
                cards = await runtime.async_card_catalog(device_id)
            return next((item for item in cards if item["id"] == msg["card_id"]), None)

        try:
            if suffix == "list_dashboard_cards":
                if catalog_device_id is not None:
                    cards = await runtime.async_cards_for_catalog_device(catalog_device_id)
                    installed_only = False
                else:
                    cards = await runtime.async_card_catalog(device_id)
                    installed_only = device_id is None
                items = await runtime.cards.async_list(cards, installed_only=installed_only)
                # Suggest a config only when the selected device has one enabled climate entity.
                climates = [
                    entry.entity_id for entry in er.async_entries_for_device(er.async_get(hass), device_id)
                    if entry.domain == "climate" and entry.disabled_by is None
                ] if device_id else []
                reply = {"items": items, "entity": climates[0] if len(climates) == 1 else None}
            else:
                remove = suffix == "remove_dashboard_card"
                if not remove and not runtime.registry.allow_install:
                    raise CardError("local_preview")
                await runtime.cards.async_change(
                    msg["card_id"], resolve_card, digest=msg.get("sha256"), selection=msg.get("selection"), remove=remove,
                )
                await runtime.async_refresh_extension_updates()
                reply = {"success": True}
        except (CardError, HomeAssistantError, OSError) as error:
            code = str(error) if isinstance(error, CardError) else "card_operation_failed"
            connection.send_error(message_id, code, "Dashboard card operation could not be completed")
            return
    elif suffix == "get_overview":
        try:
            reply = await _overview(runtime, connection.user.id, msg)
        except CursorError:
            connection.send_error(message_id, "stale_cursor", "Restart the overview")
            return
    elif suffix == "list_supported_devices":
        items = await runtime.async_supported_devices()
        try:
            reply = _page(runtime, items, msg, "supported", runtime.registry.catalog_token())
        except CursorError:
            connection.send_error(message_id, "stale_cursor", "Restart the list from the first page")
            return
    elif suffix == "get_catalog_device":
        reply = await runtime.async_catalog_device(msg["catalog_device_id"])
    elif suffix.endswith("_quirk"):
        try:
            reply = await _quirk(runtime, connection.user.id, suffix, msg)
            if reply.get("quirk") is not None:
                # Include the current configuration after removal as well as on first display.
                reply["quirk"]["zha_configured"] = zha_configured(hass)
        except QuirkPreflightError as error:
            code = str(error)
            code = code if code in _QUIRK_ERRORS else "quirk_unavailable"
            runtime.events.record("quirk_failure", error=code)
            connection.send_error(message_id, code,
                                  "Quirk operation could not be completed")
            return
        if suffix in {"approve_quirk", "verify_quirk", "rollback_quirk"}:
            runtime.events.record("quirk_transition")
        if suffix in {"approve_quirk", "rollback_quirk"}:
            await runtime.async_refresh_extension_updates()
    elif suffix.endswith("_blueprint") or suffix in {"get_blueprint_lifecycle", "list_blueprint_installations"}:
        try:
            reply = await _blueprint(runtime, connection, suffix, msg)
        except (ArtifactError, BlueprintHAError, JournalError, LifecycleError, TargetError) as error:
            code = str(error)
            if code not in SAFE_ERRORS:
                code = "verification_failed"
            runtime.events.record("blueprint_failure", error=code)
            connection.send_error(message_id, code, "Blueprint operation could not be completed")
            return
        if suffix in {"approve_blueprint", "recover_blueprint"} and reply.get("state") in {"succeeded", "rolled_back"}:
            await runtime.async_refresh_extension_updates()
    else:
        current = runtime.registry.catalog
        view, revision = await runtime.async_view(include_updates=suffix == "list_devices")
        if suffix == "list_devices":
            if current is not runtime.registry.catalog:
                connection.send_error(message_id, "stale_cursor", "Restart the list from the first page")
                return
            runtime.discovery.annotate(view, connection.user.id)
        if suffix == "get_extension":
            reply = view.extension(msg["extension_id"], msg.get("device_id"))
        else:
            items = view.devices if suffix == "list_devices" else view.blueprints(msg.get("device_id"))
            try:
                reply = None if items is None else _page(runtime, items, msg, view.inventory_revision, revision)
            except CursorError:
                connection.send_error(message_id, "stale_cursor", "Restart the list from the first page")
                return

    # A worker result for an unloaded entry must not be returned on an old request.
    if active_runtime(hass) is not runtime:
        connection.send_error(message_id, "not_ready", "Sonoff Device Hub is not ready")
    elif reply is None:
        connection.send_error(message_id, "not_found", "Device or blueprint not found")
    else:
        connection.send_result(message_id, reply)


async def _blueprint(runtime: Runtime, connection: websocket_api.ActiveConnection, suffix: str, msg: dict) -> dict:
    """Run one typed blueprint command after native administrator authorization."""
    owner = connection.user.id
    lifecycle = runtime.blueprints
    if suffix == "get_blueprint_lifecycle":
        return await lifecycle.async_status(owner, msg["extension_id"])
    if suffix == "list_blueprint_installations":
        return await lifecycle.async_list_installed(owner)
    if suffix == "prepare_blueprint":
        plan = await lifecycle.async_plan(owner=owner, extension_id=msg["extension_id"], action=msg["action"])
        runtime.events.record("blueprint_preflight", correlation=UUID(plan["plan_id"]))
        return plan
    if suffix == "approve_blueprint":
        result = await lifecycle.async_approve(owner=owner, plan_id=msg["plan_id"], key=msg["idempotency_key"])
    else:
        result = await lifecycle.async_recover(owner=owner, operation_id=msg["operation_id"])
    runtime.events.record(
        "blueprint_result" if result["state"] in {"succeeded", "rolled_back"} else "blueprint_failure",
        correlation=UUID(result["operation_id"]), error=result["error"],
    )
    return result


async def _quirk(runtime: Runtime, owner: str, suffix: str, msg: dict) -> dict:
    """Display from catalog+journal; download the reviewed artifact only for prepare."""
    extension_id = msg.get("extension_id")
    device_id = msg.get("device_id")
    device_model = None
    # An explicit extension ID must still match the device when both are supplied.
    if device_id is not None:
        view, _ = await runtime.async_view()
        device = next((item for item in view.devices if item["id"] == device_id), None)
        matches = [
            item["id"] for item in (device["applicable_extensions"] if device else [])
            if item["type"] == "zha_quirk" and item["state"] == "compatible"
            and (extension_id is None or item["id"] == extension_id)
        ]
        extension_id = matches[0] if matches else None
        device_model = device.get("model") if device else None
    if extension_id is None:
        if suffix == "get_quirk":
            return {"quirk": None}
        raise QuirkPreflightError("quirk_unavailable")

    if suffix == "prepare_quirk" and msg["action"] != "remove" and not zha_configured(runtime.hass):
        raise QuirkPreflightError("zha_not_configured")

    if suffix == "get_quirk":
        return {
            "quirk": await runtime.async_quirk_display_status(
                    extension_id, owner=owner, device_id=device_id, device_model=device_model,
            ),
        }

    await runtime.async_init_quirks()
    lifecycle = runtime.quirks
    if lifecycle is None:
        raise QuirkPreflightError("quirk_unavailable")
    if suffix == "prepare_quirk":
        action = msg["action"]
        candidate = None
        generation = runtime.registry.source_generation
        if action != "remove":
            binding = await runtime.async_ensure_quirk_binding(extension_id)
            candidate = binding.candidate
        return await lifecycle.async_prepare(
            owner, GLOBAL_DEVICE_ID, action, extension_id, candidate, source_generation=generation,
        )
    result = {}
    if suffix == "approve_quirk":
        # The original plan owns the approved bytes even if the catalog source changed.
        approval = await lifecycle.async_approve(
            owner, msg["plan_id"], extension_id=extension_id,
            remove_only=not runtime.registry.allow_install,
            source_generation=runtime.registry.source_generation,
        )
        result["restart_required"] = approval["restart_required"]
    else:
        operation_id = msg["operation_id"]
        active = lifecycle.status()
        if active.get("extension_id") != extension_id or active.get("operation_id") != operation_id:
            raise QuirkPreflightError("invalid_operation")
        if suffix == "verify_quirk":
            await lifecycle.async_verify(owner, operation_id)
        else:
            await lifecycle.async_rollback(owner, operation_id)
    result["quirk"] = await runtime.async_quirk_display_status(
        extension_id, owner=owner, device_id=device_id, device_model=device_model,
    )
    return result



@callback
def register_commands(hass: HomeAssistant) -> None:
    """Register each command once with strict schema and native admin checks."""
    page = {probatio.Optional("cursor"): _CURSOR, probatio.Optional("limit"): _limit}
    device = {probatio.Optional("device_id"): _DEVICE}
    catalog_device = {probatio.Optional("catalog_device_id"): _CATALOG_DEVICE}
    card_scope = {**device, **catalog_device}
    commands = {
        "get_status": {},
        "get_catalog_status": {},
        "get_catalog_source": {},
        "cancel_package": {"token": _OPERATION},
        "package_blueprint": {"extension_id": _EXTENSION, "digest": _DIGEST},
        "set_catalog_source": {
            "mode": probatio.All(str, probatio.Match(r"^(bundled|package)\Z")),
            probatio.Optional("token"): _OPERATION,
            probatio.Optional("digest"): _DIGEST,
        },
        "get_quirk": {**device, probatio.Optional("extension_id"): _EXTENSION},
        "prepare_quirk": {"action": _QUIRK_ACTION, **device, probatio.Optional("extension_id"): _EXTENSION},
        "approve_quirk": {"plan_id": _OPERATION, **device, probatio.Optional("extension_id"): _EXTENSION},
        "verify_quirk": {"operation_id": _OPERATION, **device},
        "rollback_quirk": {"operation_id": _OPERATION, **device},
        "compare_extension_updates": {},
        "mark_extensions_seen": {
            "device_id": _DEVICE,
            "discovery_token": _DIGEST,
            "extensions": probatio.All(
                list, probatio.Length(min=1, max=201),
                [probatio.Schema({
                    "type": probatio.All(str, probatio.Match(r"^(blueprint|zha_quirk|dashboard_card)\Z")),
                    "id": _EXTENSION,
                }, required=True)],
            ),
        },
        "list_dashboard_cards": card_scope,
        "install_dashboard_card": {
            "card_id": _CARD,
            probatio.Optional("sha256"): _DIGEST,
            probatio.Optional("selection"): _DIGEST,
            probatio.Optional("device_id"): _DEVICE,
            probatio.Optional("catalog_device_id"): _CATALOG_DEVICE,
        },
        "remove_dashboard_card": {
            "card_id": _CARD,
            probatio.Optional("device_id"): _DEVICE,
            probatio.Optional("catalog_device_id"): _CATALOG_DEVICE,
        },
        "get_overview": page,
        "list_devices": page,
        "list_supported_devices": page,
        "get_catalog_device": {"catalog_device_id": _CATALOG_DEVICE},
        "list_extensions": {**page, **device},
        "get_extension": {"extension_id": _EXTENSION, **device},
        "get_blueprint_lifecycle": {"extension_id": _EXTENSION},
        "list_blueprint_installations": {},
        "prepare_blueprint": {"extension_id": _EXTENSION, "action": _BLUEPRINT_ACTION},
        "approve_blueprint": {"plan_id": _OPERATION, "idempotency_key": _OPERATION},
        "recover_blueprint": {"operation_id": _OPERATION},
    }
    schemas = {
        f"{DOMAIN}/{suffix}": probatio.Schema({"type": f"{DOMAIN}/{suffix}", "id": int, **fields}, required=True)
        for suffix, fields in commands.items()
    }

    async def validate_and_handle(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
        """Reject command fields without echoing their values to HA or the client."""
        try:
            validated = schemas[msg["type"]](msg)
        except probatio.Invalid:
            connection.send_error(msg["id"], "invalid_format", "Invalid Sonoff Device Hub request")
            return
        runtime = active_runtime(hass)
        if runtime and msg["type"].split("/", 1)[1] in {
            "set_catalog_source", "approve_quirk", "install_dashboard_card", "package_blueprint",
        }:
            async with runtime.registry.mutation_lock:
                await _handle(hass, connection, validated)
        else:
            await _handle(hass, connection, validated)

    # HA validates its native envelope. Validate our command fields after HA
    # authorization because its automatic command errors log rejected values.
    for command in schemas:
        envelope = probatio.All(probatio.Schema({"type": command}, extra=probatio.ALLOW_EXTRA))
        handler = websocket_api.require_admin(websocket_api.async_response(validate_and_handle))
        websocket_api.async_register_command(hass, websocket_api.websocket_command(envelope)(handler))
