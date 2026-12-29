"""Project the HA device registry and match curated SONOFF rules."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from hashlib import sha256
import json

from homeassistant.helpers import device_registry as dr
from homeassistant.core import HomeAssistant

from ..quirks.quirk_source import QuirkSourceError, quirk_extension_id
from ..catalog.registry_schema import (
    blueprint_id, card_id_from_ref, catalog_blueprint_version, catalog_card_version,
    catalog_quirk_version, humanize_blueprint,
)


@dataclass(frozen=True)
class LocalDevice:
    """The minimum local device metadata needed by the matcher."""

    id: str
    name: str
    manufacturer: str | None
    model: str | None
    model_id: str | None
    integration: str


def collect_devices(
    registry: dr.DeviceRegistry, entry_ids: list[str], integration: str,
) -> tuple[list[LocalDevice], int]:
    """Read physical device records for one integration without querying a device."""
    devices = []
    excluded = 0
    for entry_id in entry_ids:
        for entry in dr.async_entries_for_config_entry(registry, entry_id):
            if entry.disabled_by is not None or entry.entry_type is dr.DeviceEntryType.SERVICE:
                excluded += 1
                continue
            if integration == "zha":
                if (
                    not any(domain == "zha" for domain, _ in entry.identifiers)
                    or not any(kind == dr.CONNECTION_ZIGBEE for kind, _ in entry.connections)
                ):
                    excluded += 1
                    continue
            elif integration == "mqtt":
                if not any(domain == "mqtt" for domain, _ in entry.identifiers):
                    excluded += 1
                    continue
            else:
                excluded += 1
                continue
            devices.append(LocalDevice(
                entry.id,
                entry.name_by_user or entry.name or entry.model or entry.model_id or "SONOFF",
                entry.manufacturer, entry.model, entry.model_id, integration,
            ))
    return devices, excluded


def read_inventory(hass: HomeAssistant, *, sort_devices: bool = True) -> tuple[list[LocalDevice], int]:
    """Take a fresh metadata-only snapshot of enabled ZHA and MQTT ownership."""
    registry = dr.async_get(hass)
    devices: list[LocalDevice] = []
    excluded = 0
    for integration in ("zha", "mqtt"):
        entries = hass.config_entries.async_entries(
            integration, include_ignore=False, include_disabled=False,
        )
        found, skipped = collect_devices(registry, [entry.entry_id for entry in entries], integration)
        devices.extend(found)
        excluded += skipped
    if not sort_devices:
        return devices, excluded
    return sorted(
        devices,
        key=lambda device: ((device.name or "").casefold(), (device.model_id or device.model or "").casefold(), device.id),
    ), excluded


def _match(device: LocalDevice, rules: list[tuple[str, dict]]) -> tuple[str | None, str]:
    """Evaluate raw AND predicates, OR alternatives and ambiguous identities."""
    matched = set()
    unresolved = False
    for identity, predicates in rules:
        unknown = False
        for field, expected in predicates.items():
            value = getattr(device, field)
            if value and value != expected:
                break
            unknown |= not value
        else:
            if unknown:
                unresolved = True
            else:
                matched.add(identity)

    if len(matched) > 1:
        return None, "ambiguous_identity"
    if matched:
        return matched.pop(), "supported"
    return None, "missing_evidence" if unresolved or not (device.model or device.model_id) else "no_rule"


def _index_catalog(catalog: dict) -> tuple[dict[str, dict], dict[str, dict[str, list[str]]], dict[str, list[str]], dict[str, list[tuple[str, dict]]]]:
    """Build device lookup, stem/quirk reverse maps, and manufacturer+integration match rules."""
    devices = {item["id"]: item for item in catalog.get("devices", [])}
    stem_devices: dict[str, dict[str, list[str]]] = defaultdict(dict)
    quirk_devices: dict[str, list[str]] = defaultdict(list)
    rules: dict[str, list[tuple[str, dict]]] = defaultdict(list)
    for device_id, item in devices.items():
        for stem, platforms in item["blueprints"].items():
            stem_devices[stem][device_id] = platforms
        for quirk_path in item.get("quirks", []) or []:
            quirk_devices[quirk_path].append(device_id)
        for rule in item["match_rules"]:
            predicates = rule["predicates"]
            key = f"{rule['integration']}:{predicates['manufacturer']}"
            rules[key].append((device_id, predicates))
    return devices, dict(stem_devices), dict(quirk_devices), rules


@dataclass
class DiscoveryView:
    """Assemble filtered device/blueprint DTOs from one local snapshot."""

    devices: list[dict]
    extensions: list[dict]
    details: dict[str, dict]
    supported_models: dict[str, str | None]
    card_models: dict[tuple[str, str], str]
    counts: dict[str, int]
    inventory_revision: str
    supported: list[dict] | None = None

    def blueprints(self, device_id: str | None) -> list[dict] | None:
        """Return the catalog or the compatible subset for an eligible device."""
        if device_id is None:
            return self.extensions
        if device_id not in self.supported_models:
            return None
        model = self.supported_models[device_id]
        platform = next(d["integration"] for d in self.devices if d["id"] == device_id)
        return [
            item for item in self.extensions
            if platform in self.details[item["id"]]["device_ids"].get(model, ())
            and item["selection"]["state"] == "available"
        ]

    def extension(self, extension_id: str, device_id: str | None) -> dict | None:
        """Return one blueprint and, when asked, the selected device's match."""
        item = self.details.get(extension_id)
        if item is None:
            return None
        if device_id is None:
            return {key: value for key, value in item.items() if key != "device_ids"}
        if device_id not in self.supported_models:
            return None
        device = next(device for device in self.devices if device["id"] == device_id)
        if device["integration"] in item["device_ids"].get(self.supported_models[device_id], ()):
            reason = "supported" if item["selection"]["state"] == "available" else "release_unavailable"
            state = "compatible" if item["selection"]["state"] == "available" else (
                "unknown" if item["selection"]["state"] == "unknown" else "incompatible"
            )
        elif device["state"] == "unknown":
            reason = device["reasons"][0]
            state = "unknown"
        else:
            reason = "no_rule"
            state = "incompatible"
        return {
            **{key: value for key, value in item.items() if key != "device_ids"},
            "match": {"state": state, "reasons": [reason]},
        }


def build_view(
    inventory: tuple[list[LocalDevice], int],
    catalog: dict | None,
    version: str,
    updates: set[tuple[str, str]] | None = None,
    *,
    unique_matches: bool = False,
    overview: bool = False,
) -> DiscoveryView:
    """Build bounded DTOs and apply updates to compatible extension bindings."""
    del version
    source, excluded = inventory
    if unique_matches:
        # Notification eligibility depends only on match fields, not names or HA ids.
        source = list({(d.integration, d.manufacturer, d.model, d.model_id): d for d in source}.values())
    data = catalog or {}
    catalog_devices, stem_devices, quirk_devices, rules = _index_catalog(data)
    cards = {item["id"]: item for item in data.get("dashboard", [])}
    card_rules: dict[str, list[tuple[str, dict]]] = defaultdict(list)
    card_identities = {}
    # Derive card bindings from canonical identity and the integration that supplies its entities.
    for catalog_device in catalog_devices.values():
        for ref in catalog_device.get("dashboard", []):
            card_id = card_id_from_ref(ref)
            for integration in cards[card_id]["integrations"]:
                manufacturer = catalog_device["manufacturer"]
                field = "model_id" if integration == "mqtt" else "model"
                for model in catalog_device["model"]:
                    card_identities[(integration, manufacturer, model, card_id)] = catalog_device["id"]
                    card_rules[f"{integration}:{manufacturer}"].append((
                        card_id, {"manufacturer": manufacturer, field: model},
                    ))
    models = {key: item["model"] for key, item in catalog_devices.items()}
    update_ids = updates or set()

    extensions = []
    details = {}
    typed = []

    for relative, device_ids in sorted(stem_devices.items()):
        identity = blueprint_id(relative)
        selected = {"state": "available", "version": catalog_blueprint_version(data, identity)}
        typed.append({
            "id": identity, "type": "blueprint", "selection": selected,
            "device_ids": device_ids, "source_path": relative,
        })
        model_labels = [model for key in device_ids for model in models[key]]
        summary = {
            "id": identity,
            "name": humanize_blueprint(relative, model_labels),
            "selection": selected,
            "models": model_labels,
            "publisher": "SONOFF",
            "test_only": False,
            "repository": "",
            "source_path": relative,
        }
        extensions.append(summary)
        details[identity] = {
            **summary,
            # Filled on get_extension via HA-style URL preview (not stored in catalog).
            "description": "",
            "device_ids": device_ids,
        }

    for quirk_path, device_ids in sorted(quirk_devices.items()):
        try:
            extension_id = quirk_extension_id(quirk_path)
        except QuirkSourceError:
            continue
        selected = {"state": "available", "version": catalog_quirk_version(data, extension_id)}
        typed.append({
            "id": extension_id, "type": "zha_quirk", "selection": selected,
            "device_ids": device_ids, "quirk_path": quirk_path,
        })

    devices = []
    matched: dict[str, list[str]] = defaultdict(list)
    model_for_device = {}
    card_models = {}
    reasons = Counter()
    for device in source:
        rule_key = f"{device.integration}:{device.manufacturer}"
        if device.manufacturer != "SONOFF" and rule_key not in rules and rule_key not in card_rules:
            excluded += 1
            continue
        model, _ = _match(device, rules.get(rule_key, []))
        # Evaluate each card independently. Different cards can match the same device.
        candidates: dict[str, list[tuple[str, dict]]] = defaultdict(list)
        for card_id, predicates in card_rules.get(rule_key, []):
            candidates[card_id].append((card_id, predicates))
        card_matches = {
            card_id for card_id, candidates_for_card in candidates.items()
            if card_id in cards and _match(device, candidates_for_card)[0] is not None
        }
        if overview:
            # Include card-only models even if the rule-based match was absent.
            if model:
                matched[model].append(device.id)
            sku = device.model_id if device.integration == "mqtt" else device.model
            for card_id in card_matches:
                identity = card_identities[device.integration, device.manufacturer, sku, card_id]
                if not matched[identity] or matched[identity][-1] != device.id:
                    matched[identity].append(device.id)
        # Keep device counts, Updates and New tied to the same compatible extensions.
        applicable = []
        for item in typed:
            matches = (
                item["selection"]["state"] == "available"
                and (device.integration in item["device_ids"].get(model, ())
                     if item["type"] == "blueprint"
                     else model in item["device_ids"] and device.integration == "zha")
            )
            applicable.append({
                "id": item["id"], "type": item["type"], "state": "compatible" if matches else "incompatible",
            })
        applicable.extend({"id": card_id, "type": "dashboard_card", "state": "compatible"}
                          for card_id in card_matches)
        compatible = {(item["type"], item["id"]) for item in applicable if item["state"] == "compatible"}
        if not compatible:
            excluded += 1
            continue
        model_for_device[device.id] = model
        # A card can match even when no Blueprint/Quirk rule matches this integration.
        card_model = device.model_id if device.integration == "mqtt" else device.model
        for card_id in card_matches:
            card_models[device.id, card_id] = card_identities[
                device.integration, device.manufacturer, card_model, card_id
            ]
        reasons["supported"] += 1
        devices.append({
            "id": device.id,
            "name": device.name,
            # Z2M often puts a long product title in model and the SKU in model_id.
            "model": device.model_id or device.model,
            "integration": device.integration,
            "state": "compatible",
            "reasons": ["supported"],
            "compatible_count": len(compatible),
            "update_available": not compatible.isdisjoint(update_ids),
            "applicable_extensions": sorted(applicable, key=lambda item: item["id"]),
        })

    devices.sort(key=lambda item: (
        (item["name"] or "").casefold(),
        (item["model"] or "").casefold(),
        item["id"],
    ))
    revision = sha256(json.dumps(
        [[d.id, d.name, d.manufacturer, d.model, d.model_id, d.integration] for d in source],
        separators=(",", ":"),
    ).encode()).hexdigest()
    return DiscoveryView(
        devices, sorted(extensions, key=lambda item: item["id"]), details, model_for_device, card_models,
        {"eligible_count": len(devices), "matched_count": reasons["supported"],
         "unknown_count": sum(device["state"] == "unknown" for device in devices),
         "excluded_count": excluded, "reason_counts": dict(reasons)},
        revision,
        _supported_rows(catalog_devices, cards, matched, update_ids) if overview else None,
    )


def _integrations_for_device(catalog_device: dict, cards: dict[str, dict]) -> list[str]:
    """Union match-rule and dashboard-card integrations for one catalog identity."""
    found: set[str] = set()
    for rule in catalog_device.get("match_rules") or []:
        found.add(rule["integration"])
    for ref in catalog_device.get("dashboard") or []:
        card = cards.get(card_id_from_ref(ref))
        if card:
            found.update(card.get("integrations") or ())
    return sorted(found)


def build_supported_devices(
    inventory: tuple[list[LocalDevice], int],
    catalog: dict | None,
    updates: set[tuple[str, str]] | None = None,
) -> list[dict]:
    """Project every catalog device id; inventory only fills optional in-home matches."""
    data = catalog or {}
    catalog_devices, _, quirk_devices, rules = _index_catalog(data)
    cards = {item["id"]: item for item in data.get("dashboard", [])}
    update_ids = updates or set()
    source, _ = inventory
    # Map catalog identity -> matched HA device ids (informational only).
    matched: dict[str, list[str]] = defaultdict(list)
    for device in source:
        rule_key = f"{device.integration}:{device.manufacturer}"
        model, _ = _match(device, rules.get(rule_key, []))
        if model:
            matched[model].append(device.id)
        # Card-only MQTT matches (e.g. TRV-ZBL) still count as in-home for that identity.
        for catalog_id, item in catalog_devices.items():
            for ref in item.get("dashboard") or []:
                card_id = card_id_from_ref(ref)
                card = cards.get(card_id)
                if not card or device.integration not in card.get("integrations", []):
                    continue
                field = "model_id" if device.integration == "mqtt" else "model"
                if device.manufacturer == item["manufacturer"] and getattr(device, field) in item["model"]:
                    if device.id not in matched[catalog_id]:
                        matched[catalog_id].append(device.id)

    return _supported_rows(catalog_devices, cards, matched, update_ids)


def _supported_rows(catalog_devices: dict, cards: dict, matched: dict, update_ids: set) -> list[dict]:
    """Project Supported from the same matches as My Devices on overview requests."""
    # Preserve catalog order and include models with no local devices.
    rows = []
    for device_id, item in sorted(catalog_devices.items(), key=lambda pair: pair[0]):
        blueprint_ids = [blueprint_id(path) for path in item.get("blueprints") or []]
        quirk_ids = []
        for path in item.get("quirks") or []:
            try:
                quirk_ids.append(quirk_extension_id(path))
            except QuirkSourceError:
                continue
        card_ids = [card_id_from_ref(ref) for ref in item.get("dashboard") or []]
        home_ids = matched.get(device_id, [])
        rows.append({
            "id": device_id,
            "manufacturer": item["manufacturer"],
            "model": item["model"],
            "integrations": _integrations_for_device(item, cards),
            "blueprint_count": len(blueprint_ids),
            "quirk_count": len(quirk_ids),
            "card_count": len(card_ids),
            "extension_count": len(blueprint_ids) + len(quirk_ids) + len(card_ids),
            "update_available": any(
                (kind, extension_id) in update_ids
                for kind, ids in (("blueprint", blueprint_ids), ("zha_quirk", quirk_ids), ("dashboard_card", card_ids))
                for extension_id in ids
            ),
            "matched_count": len(home_ids),
            "matched_device_ids": home_ids,
        })
    return rows


def catalog_device_detail(catalog: dict | None, catalog_device_id: str) -> dict | None:
    """Return model-scoped blueprints, quirks, and integration-labeled cards."""
    data = catalog or {}
    catalog_devices, _, _, _ = _index_catalog(data)
    item = catalog_devices.get(catalog_device_id)
    if item is None:
        return None
    cards = {entry["id"]: entry for entry in data.get("dashboard", [])}
    blueprints = []
    for relative, platforms in item["blueprints"].items():
        identity = blueprint_id(relative)
        blueprints.append({
            "id": identity,
            "name": humanize_blueprint(relative, item["model"]),
            "integrations": list(platforms),
            "source_path": relative,
            "test_only": False,
        })
    quirks = []
    for path in item.get("quirks") or []:
        try:
            quirks.append({"id": quirk_extension_id(path), "quirk_path": path})
        except QuirkSourceError:
            continue
    dashboard = []
    for ref in item.get("dashboard") or []:
        card_id = card_id_from_ref(ref)
        card = cards.get(card_id)
        if card is None:
            continue
        dashboard.append({
            "id": card["id"],
            "title": card.get("title", card["id"]),
            "description": card.get("description") or "",
            "integrations": list(card.get("integrations") or ()),
            "repository": "",
            "source": "extensions",
        })
    return {
        "id": catalog_device_id,
        "manufacturer": item["manufacturer"],
        "model": item["model"],
        "integrations": _integrations_for_device(item, cards),
        "blueprints": blueprints,
        "quirks": quirks,
        "dashboard": dashboard,
    }
