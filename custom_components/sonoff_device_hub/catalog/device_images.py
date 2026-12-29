"""Read packaged artwork referenced by the active catalog."""

from uuid import NAMESPACE_URL, uuid5

from .local_package import Package
from .registry import Registry
from .registry_schema import CatalogError


def image_id(source: str, url: str) -> str:
    """Use a stable filesystem-safe name per source and image path, independent of model."""
    return uuid5(NAMESPACE_URL, f"{source}\n{url}").hex


class DeviceImages:
    """Serve only current catalog references from the active package."""

    def __init__(self, registry: Registry) -> None:
        """Keep image lookup bound to this Hub instance."""
        self.registry = registry

    async def async_read(self, key: str) -> bytes | None:
        """Resolve an opaque ID against the current package before reading bytes."""
        registry = self.registry
        current = registry.catalog
        package = registry.package
        if current is None or not isinstance(package, Package):
            return None
        urls = {image_id(registry.source_key, item["image"]): item["image"]
                for item in current.data["devices"] if "image" in item}
        path = urls.get(key)
        if path is None:
            return None
        try:
            return package.read(path)
        except CatalogError:
            return None
