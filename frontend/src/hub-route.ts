/** Hub pages encoded in the panel URL. Home has no Hub query keys. */
export type HubPage =
  | { page: "home" }
  | { page: "supported" }
  | { page: "device"; id: string }
  | { page: "model"; id: string }
  | { page: "source" }
  | { page: "cards" };

export type DeviceFilters = {
  query: string; integration: "all" | "zha" | "mqtt"; status: "all" | "updates" | "new";
};

/** Per-history-record Hub state. HA may keep other fields on the same object. */
export type HubRecord = {
  id: string;
  sourceId?: string;
  sourceHref?: string;
  deviceFilters?: DeviceFilters;
  supportedQuery?: string;
  scrollTop?: number;
};

export const HUB_ROUTE = "sonoff-device-hub";
const HUB_KEYS = ["device", "model", "view"] as const;
const VIEWS = new Set(["supported", "source", "cards"]);
const RESOURCE_ID = /^[a-zA-Z0-9_-]{1,64}$/;

/** True when the browser is already on this panel path. */
export function hubRouteShown(pathname = window.location.pathname): boolean {
  return pathname.split("/").includes(HUB_ROUTE);
}

/** Read Hub keys only. Duplicate, empty, conflicting or unknown values are invalid. */
export function parseHubSearch(search: string): HubPage | "invalid" {
  const params = new URLSearchParams(search.startsWith("?") ? search.slice(1) : search);
  const values = {
    device: params.getAll("device"),
    model: params.getAll("model"),
    view: params.getAll("view"),
  };
  if (HUB_KEYS.some((key) => values[key].length > 1)) return "invalid";
  const present = HUB_KEYS.filter((key) => values[key].length === 1);
  if (present.length > 1) return "invalid";
  if (!present.length) return { page: "home" };
  if (present[0] === "device" || present[0] === "model") {
    const id = values[present[0]][0];
    if (!id || !RESOURCE_ID.test(id)) return "invalid";
    return present[0] === "device" ? { page: "device", id } : { page: "model", id };
  }
  const view = values.view[0];
  if (!view || !VIEWS.has(view)) return "invalid";
  if (view === "supported") return { page: "supported" };
  if (view === "source") return { page: "source" };
  return { page: "cards" };
}

/** Keep HA query keys and replace only the Hub page keys. */
export function hubHref(page: HubPage, current = window.location.href): string {
  const url = new URL(current, window.location.origin);
  for (const key of HUB_KEYS) url.searchParams.delete(key);
  if (page.page === "supported") url.searchParams.set("view", "supported");
  if (page.page === "source") url.searchParams.set("view", "source");
  if (page.page === "cards") url.searchParams.set("view", "cards");
  if (page.page === "device") url.searchParams.set("device", page.id);
  if (page.page === "model") url.searchParams.set("model", page.id);
  return url.pathname + url.search + url.hash;
}

/** Compare two Hub pages without looking at list filters. */
export function sameHubPage(left: HubPage, right: HubPage): boolean {
  if (left.page !== right.page) return false;
  if (left.page === "device" && right.page === "device") return left.id === right.id;
  if (left.page === "model" && right.page === "model") return left.id === right.id;
  return true;
}

/** Read the Hub record without dropping HA fields that share history.state. */
export function readHubRecord(state: unknown = history.state): HubRecord | undefined {
  if (!state || typeof state !== "object") return;
  const record = (state as { sonoffDeviceHub?: unknown }).sonoffDeviceHub;
  if (!record || typeof record !== "object") return;
  const value = record as HubRecord;
  return typeof value.id === "string" && value.id ? value : undefined;
}

/** Write a Hub record while keeping any HA fields already stored on this entry. */
export function writeHubHistory(
  mode: "push" | "replace", href: string, record: HubRecord, current: unknown = history.state,
): void {
  const base = current && typeof current === "object" ? current as Record<string, unknown> : {};
  const next = { ...base, sonoffDeviceHub: record };
  if (mode === "push") history.pushState(next, "", href);
  else history.replaceState(next, "", href);
}

/** Create a record id for a newly opened or restored Hub entry. */
export function newHubRecordId(): string {
  return crypto.randomUUID();
}

/** Fixed parent used when a detail or list has no usable history source. */
export function parentHubPage(page: HubPage): HubPage {
  if (page.page === "model") return { page: "supported" };
  return { page: "home" };
}
