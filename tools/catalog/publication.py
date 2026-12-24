"""Select production resources independently of the Preview catalog."""

import sys

from catalog_sources import SEMVER

KINDS = ("blueprints", "quirks", "dashboard")


def publication_plan(previous: dict, declared: dict) -> dict:
    """Compare complete source declarations with the last production versions."""
    plan = {}
    for kind in KINDS:
        published = previous.get(kind, {})
        sources = declared[kind]
        plan[kind] = {}
        for key in sorted(published.keys() | sources.keys()):
            old = published.get(key, {}).get("version")
            source = sources.get(key, {})
            new = source.get("version")
            upstream = kind == "dashboard" and "repository" in source
            if key not in sources:
                action = "remove"
            elif not SEMVER.fullmatch(new or ""):
                # Only an unresolved upstream release may fall back to a live entry.
                if key not in published or not upstream:
                    raise ValueError(f"unverified version: {kind}/{key}")
                action = "hold-unresolved"
            elif key not in published:
                action = "add"
            elif upstream and old is None:
                # A historical placeholder has no downloadable version to downgrade.
                action = "upgrade"
            elif upstream and not SEMVER.fullmatch(old or ""):
                action = "hold-unresolved"
            elif not SEMVER.fullmatch(old or ""):
                raise ValueError(f"invalid production version: {kind}/{key}")
            else:
                # Compare numbers so 1.0.10 follows 1.0.9.
                before = tuple(map(int, old.split(".")))
                after = tuple(map(int, new.split(".")))
                action = "upgrade" if after > before else "hold-downgrade" if after < before else "keep"
            if upstream and action not in ("add", "upgrade"):
                # Check the original release tag, including its optional v prefix.
                url = published[key].get("download_url") or ""
                tag = url.partition("/releases/download/")[2].partition("/")[0]
                if tag and tag in source.get("blocked_tags", []):
                    action = "disable"
            plan[kind][key] = action
            stream = sys.stderr if action.startswith("hold-") else sys.stdout
            print(f"{kind}/{key} {old or '-'} -> {new or '-'} {action}", file=stream)
            if kind == "dashboard" and action in ("add", "upgrade") and sources[key].get("release"):
                print(f"  {published.get(key, {}).get('download_url', '-')} -> {sources[key]['release']['url']}")
    return plan


def production_devices(previous: list, current: list, plan: dict, verified: set[str] | None = None) -> list:
    """Keep live associations for held resources and apply only admitted changes."""
    live = {device["id"]: device for device in previous}
    sources = {device["id"]: device for device in current}
    if len(sources) != len(current):
        raise ValueError("duplicate source device")
    # Carry version-locked links across an exact regrouping of published variants.
    for key, group in sources.items():
        models = group.get("model")
        if not isinstance(models, list) or len(models) < 2 or live.get(key, {}).get("model") == models:
            continue
        members = [d for d in live.values() if d["manufacturer"] == group["manufacturer"]
                   and len(d["model"]) == 1 and d["model"][0] in models]
        if not members:
            continue
        prior = members[0]
        old_rules = sorted((r["integration"], sorted(r["predicates"].items()))
                           for d in members for r in d["match_rules"])
        wanted = sorted((r["integration"], sorted(r["predicates"].items())) for r in group["match_rules"])
        # Ignore rule IDs only. Never transfer a held resource to a new identity.
        if (sorted(d["model"][0] for d in members) != sorted(models)
                or old_rules != wanted
                or any(d.get(k) != prior.get(k) for d in members for k in KINDS)
                or any(d["id"] in sources and d["id"] != key for d in members)
                or (key in live and live[key] not in members)):
            raise ValueError(f"conflicting device match rules: {key}")
        for member in members:
            del live[member["id"]]
        live[key] = dict(prior, id=key, model=models, match_rules=group["match_rules"])
    result = []
    for key in dict.fromkeys([*live, *sources]):
        old, new = live.get(key, {}), sources.get(key, {})
        device = dict(old or new)
        # Artwork follows the current model independently of extension version locks.
        device.pop("image", None)
        if "image" in new and (not old or old.get("model") == new.get("model")):
            device["image"] = new["image"]
        for kind in KINDS:
            # Retain the ordering of existing links, including upgraded items.
            incoming = [item for item in new.get(kind, []) if plan[kind][item] in ("add", "upgrade")]
            if incoming and old and any(old.get(k) != new.get(k) for k in ("manufacturer", "model", "match_rules")):
                raise ValueError(f"conflicting device match rules: {key}")
            refs = [item for item in old.get(kind, []) if item in incoming or
                    plan[kind][item] in ("keep", "hold-downgrade", "hold-unresolved", "disable")]
            refs.extend(item for item in incoming if item not in refs)
            if kind == "blueprints":
                # Only byte-identical retained assets may receive metadata corrections.
                bindings = {}
                for item in refs:
                    use_source = item in incoming or (
                        verified and item in verified and item in new.get(kind, {})
                        and plan[kind][item] == "keep"
                        and all(old.get(k) == new.get(k) for k in ("manufacturer", "model", "match_rules"))
                    )
                    bindings[item] = (new if use_source else old)[kind][item]
                device[kind] = bindings
            elif refs or kind in device:
                device[kind] = refs
        if any(device.get(kind) for kind in KINDS):
            result.append(device)
    return result
