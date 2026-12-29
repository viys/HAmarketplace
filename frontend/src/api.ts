/** HA connection and runtime-validated Hub response types. */

export interface Connection {
  connected: boolean;
  addEventListener(event: "ready" | "disconnected", listener: () => void): void;
  removeEventListener(event: "ready" | "disconnected", listener: () => void): void;
  subscribeEvents?(listener: () => void, eventType: string): Promise<() => Promise<void>>;
}

export interface HomeAssistant {
  language?: string;
  locale?: { language?: string };
  devices?: Record<string, unknown>;
  dockedSidebar?: string;
  kioskMode?: boolean;
  auth?: { external?: { config?: { hasSidebar?: boolean } } };
  connection: Connection;
  callWS<T>(message: { type: string } & Record<string, unknown>): Promise<T>;
  fetchWithAuth(path: string, init?: RequestInit): Promise<Response>;
}

export interface DashboardCard {
  id: string;
  title: string;
  description?: string;
  element: string;
  author: string;
  repository: string;
  source: "extensions";
  state: "available" | "installed" | "external" | "yaml_pending" | "conflict";
  installed_version?: string | null;
  available_version?: string | null;
  update_available?: boolean;
  candidate_digest: string | null;
  candidate_key?: string | null;
  candidate_tag: string | null;
  installed_tag: string | null;
  resource_url: string | null;
  previous_url: string | null;
  owned: boolean;
  withdrawn: boolean;
  installable?: boolean;
}
export type QuirkAction = "install" | "update" | "remove";
export interface QuirkStatus {
  zha_configured: boolean;
  extension_id: string;
  installed_version: string | null;
  /** Null until the user Install/Update fetches the reviewed artifact. */
  available_version: string | null;
  legacy_installed: boolean;
  update_available: boolean;
  device_id: string;
  device_model: string;
  state: "idle" | "restart_required" | "rollback_restart_required" | "recovery_required" | "busy";
  operation_id: string | null;
  pending_action: QuirkAction | null;
}
export interface QuirkPlan {
  plan_id: string;
  action: QuirkAction;
  version: string;
  restart_required: true;
  backup: { source: string; destination: string } | null;
}
export interface Catalog {
  freshness: "fresh" | "missing";
  last_checked_at: string | null;
  generated_at: string | null;
  outcome: "idle" | "updated" | "unchanged" | "error";
  safe_error: string | null;
  local_preview?: boolean;
  source_mode?: "bundled" | "package";
  developer?: boolean;
  built_at?: string | null;
  imported_at?: string | null;
  package_digest?: string | null;
  package_built_at?: string | null;
  active_digest?: string | null;
}
export type MatchState = "compatible" | "unknown" | "incompatible";
export type NewExtension = { type: "blueprint" | "zha_quirk" | "dashboard_card"; id: string };
export interface Device {
  id: string;
  name: string;
  model: string | null;
  integration: "zha" | "mqtt";
  state: MatchState;
  reasons: string[];
  compatible_count: number;
  update_available?: boolean;
  new_extensions?: NewExtension[];
  discovery_token?: string;
}
export interface SupportedDevice {
  id: string;
  image_id?: string;
  manufacturer: string;
  model: string[];
  integrations: Array<"zha" | "mqtt">;
  blueprint_count: number;
  quirk_count: number;
  card_count: number;
  extension_count: number;
  matched_count: number;
  matched_device_ids: string[];
  update_available?: boolean;
}
export interface CatalogDeviceDetail {
  id: string;
  manufacturer: string;
  model: string[];
  integrations: Array<"zha" | "mqtt">;
  blueprints: Array<{ id: string; name: string; source_path: string; test_only: boolean; integrations: ("zha" | "mqtt")[] }>;
  quirks: Array<{ id: string; quirk_path: string }>;
  dashboard: Array<{
    id: string;
    title: string;
    description?: string;
    integrations: Array<"zha" | "mqtt">;
    repository: string | null | undefined;
    source: "extensions";
  }>;
}
export interface Blueprint {
  id: string;
  name: string;
  models: string[];
  publisher: string;
  license?: string | null;
  repository: string;
  test_only: boolean;
  selection: { version: string | null; state: "available" | "unknown" | "unavailable" | "revoked" };
}
export interface BlueprintDetail extends Blueprint {
  description: string;
  match?: { state: MatchState; reasons: string[] };
}
export interface BlueprintLifecycleStatus {
  imported: boolean;
  path: string | null;
  source_url: string | null;
  installed_version: string | null;
  available_version: string | null;
  update_available: boolean;
  remove_in_settings: boolean;
}
export interface InstalledBlueprint {
  extension_id: string;
  imported?: boolean;
}
export interface BlueprintPlan {
  plan_id: string;
  action: "install" | "update" | "restore" | "remove";
  version: string | null;
}
interface Page<T> {
  items: T[];
  next_cursor: string | null;
  inventory_revision: string;
  catalog_revision: string | number | null;
}

/** Recognize simple objects before inspecting any properties. */
function record(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** Accept only a string array as used by wire DTOs. */
function strings(value: unknown): value is string[] {
  return Array.isArray(value) && value.every((item) => typeof item === "string");
}

/** Verify the dashboard card response before exposing install actions. */
export function isDashboardCards(value: unknown): value is { items: DashboardCard[]; entity: string | null } {
  return record(value) && (value.entity === null || (typeof value.entity === "string" &&
    /^climate\.[a-z0-9_]+$/.test(value.entity))) && Array.isArray(value.items) && value.items.every((item) =>
    record(item) && ["id", "title", "element", "author", "repository"].every((key) => typeof item[key] === "string") &&
    (item.description === undefined || typeof item.description === "string") &&
    item.source === "extensions" &&
    ["available", "installed", "external", "yaml_pending", "conflict"].includes(String(item.state)) &&

    ["candidate_tag", "installed_tag"].every((key) => item[key] === null || typeof item[key] === "string") &&
    (item.candidate_digest === null || (typeof item.candidate_digest === "string" &&
      /^[a-f0-9]{64}$/.test(item.candidate_digest))) &&
    (item.candidate_key === undefined || item.candidate_key === null ||
      (typeof item.candidate_key === "string" && /^[a-f0-9]{64}$/.test(item.candidate_key))) &&
    (item.installable === undefined || typeof item.installable === "boolean") &&
    ["resource_url", "previous_url"].every((key) => item[key] === null || (typeof item[key] === "string" &&
      item[key].startsWith("/sonoff_device_hub_cards/"))) &&
    typeof item.owned === "boolean" && typeof item.withdrawn === "boolean");
}

// Same device ID format as the Hub WebSocket commands.
const DEVICE_ID = /^[a-zA-Z0-9_-]{1,64}$/;

/** Validate the reviewed Quirk and its restorable lifecycle state. */
export function isQuirkStatus(value: unknown): value is { quirk: QuirkStatus | null } {
  if (!record(value)) return false;
  const item = value.quirk;
  const version = /^\d+\.\d+\.\d+$/;
  return item === null || (record(item) && typeof item.zha_configured === "boolean" && typeof item.extension_id === "string" &&
    (item.available_version === null || (typeof item.available_version === "string" &&
      version.test(item.available_version))) &&
    typeof item.legacy_installed === "boolean" && typeof item.update_available === "boolean" &&
    typeof item.device_id === "string" && DEVICE_ID.test(item.device_id) &&
    typeof item.device_model === "string" && item.device_model.length > 0 &&
    (item.installed_version === null || (typeof item.installed_version === "string" &&
      version.test(item.installed_version))) &&
    ["idle", "restart_required", "rollback_restart_required", "recovery_required", "busy"].includes(String(item.state)) &&
    (item.operation_id === null || (typeof item.operation_id === "string" && /^[a-f0-9]{32}$/.test(item.operation_id))) &&
    (item.pending_action === null || ["install", "update", "remove"].includes(String(item.pending_action))));
}

/** Require the outcome of the approved file operation, including unchanged ZIP reinstalls. */
export function isQuirkApproval(value: unknown): value is { quirk: QuirkStatus | null; restart_required: boolean } {
  return record(value) && typeof value.restart_required === "boolean" && isQuirkStatus(value);
}

/** Accept only a known action and the exact artifact displayed for approval. */
export function isQuirkPlan(value: unknown): value is QuirkPlan {
  return record(value) && typeof value.plan_id === "string" && /^[a-f0-9]{32}$/.test(value.plan_id) &&
    ["install", "update", "remove"].includes(String(value.action)) &&
    typeof value.version === "string" && /^\d+\.\d+\.\d+$/.test(value.version) &&
    value.restart_required === true &&
    (value.backup === null || (record(value.backup) &&
      typeof value.backup.source === "string" && /^[^/\\\r\n]+\.py$/.test(value.backup.source) &&
      typeof value.backup.destination === "string" && /^[^/\\\r\n]+\.back$/.test(value.backup.destination)));
}

/** Validate a local extension comparison that did not fetch the catalog. */
export function isCompared(value: unknown): value is { compared: true; update_revision: number } {
  return record(value) && value.compared === true && Number.isSafeInteger(value.update_revision);
}

/** A stale discovery snapshot is never treated as a successful acknowledgement. */
export function isSeen(value: unknown): value is { seen: true } {
  return record(value) && value.seen === true;
}

/** Validate the browsing state and safe timestamps. */
export function isCatalog(value: unknown): value is Catalog {
  return record(value) &&
    (value.local_preview === undefined || typeof value.local_preview === "boolean") &&
    (value.developer === undefined || typeof value.developer === "boolean") &&
    (value.source_mode === undefined || value.source_mode === "bundled" || value.source_mode === "package") &&
    (value.active_digest === undefined || value.active_digest === null || typeof value.active_digest === "string") &&
    ["fresh", "missing"].includes(String(value.freshness)) &&
    ["idle", "updated", "unchanged", "error"].includes(String(value.outcome)) &&
    (value.safe_error === null || typeof value.safe_error === "string") &&
    [value.last_checked_at, value.generated_at].every((time) =>
      time === null || (typeof time === "string" && Number.isFinite(Date.parse(time))));
}

/** Validate local device list entries. */
export function isDevice(value: unknown): value is Device {
  return record(value) && typeof value.id === "string" && typeof value.name === "string" &&
    (value.model === null || typeof value.model === "string") &&
    (value.integration === "zha" || value.integration === "mqtt") &&
    ["compatible", "incompatible", "unknown"].includes(String(value.state)) &&
    strings(value.reasons) && Number.isSafeInteger(value.compatible_count) &&
    Number(value.compatible_count) >= 0 &&
    ((value.new_extensions === undefined && value.discovery_token === undefined) ||
      (typeof value.discovery_token === "string" && /^[a-f0-9]{64}$/.test(value.discovery_token) &&
       Array.isArray(value.new_extensions) && value.new_extensions.length <= 201 &&
       value.new_extensions.every((item) => record(item) && typeof item.id === "string" &&
         (item.type === "blueprint" || item.type === "zha_quirk" || item.type === "dashboard_card")))) &&
    (value.update_available === undefined || typeof value.update_available === "boolean");
}

/** Validate catalog Supported rows. */
export function isSupportedDevice(value: unknown): value is SupportedDevice {
  return record(value) && typeof value.id === "string" && typeof value.manufacturer === "string" &&
    (value.image_id === undefined || (typeof value.image_id === "string" && /^[a-f0-9]{32}$/.test(value.image_id))) &&
    strings(value.model) && value.model.length > 0 && Array.isArray(value.integrations) &&
    value.integrations.every((item) => item === "zha" || item === "mqtt") &&
    ["blueprint_count", "quirk_count", "card_count", "extension_count", "matched_count"].every(
      (key) => Number.isSafeInteger(value[key]) && Number(value[key]) >= 0,
    ) && strings(value.matched_device_ids) &&
    (value.update_available === undefined || typeof value.update_available === "boolean");
}

/** Validate Supported catalog detail payload. */
export function isCatalogDeviceDetail(value: unknown): value is CatalogDeviceDetail {
  return record(value) && typeof value.id === "string" && typeof value.manufacturer === "string" &&
    strings(value.model) && value.model.length > 0 && Array.isArray(value.integrations) &&
    value.integrations.every((item) => item === "zha" || item === "mqtt") &&
    Array.isArray(value.blueprints) && value.blueprints.every((item) => record(item) &&
      Array.isArray(item.integrations) && item.integrations.length > 0 &&
      item.integrations.every((integration) => integration === "zha" || integration === "mqtt") &&
      typeof item.id === "string" && typeof item.name === "string" &&
      typeof item.source_path === "string" && typeof item.test_only === "boolean") &&
    Array.isArray(value.quirks) && value.quirks.every((item) => record(item) &&
      typeof item.id === "string" && typeof item.quirk_path === "string") &&
    Array.isArray(value.dashboard) && value.dashboard.every((item) => record(item) &&
      typeof item.id === "string" && typeof item.title === "string" &&
      (item.description === undefined || typeof item.description === "string") &&
      Array.isArray(item.integrations) &&
      item.integrations.every((integration) => integration === "zha" || integration === "mqtt") &&
      item.source === "extensions");
}

/** Validate blueprint summaries, including the source shown as inert text. */
export function isBlueprint(value: unknown): value is Blueprint {
  return record(value) && typeof value.id === "string" && typeof value.name === "string" &&
    typeof value.publisher === "string" &&
    (value.license === undefined || value.license === null || typeof value.license === "string") &&
    typeof value.repository === "string" && typeof value.test_only === "boolean" &&
    strings(value.models) && record(value.selection) &&
    ["available", "unavailable", "unknown", "revoked"].includes(String(value.selection.state)) &&
    (value.selection.version === null || typeof value.selection.version === "string");
}

/** Validate detail data before allowing it into the detail region. */
export function isBlueprintDetail(value: unknown): value is BlueprintDetail {
  return record(value) && typeof value.description === "string" &&
    (value.match === undefined || (record(value.match) &&
      ["compatible", "incompatible", "unknown"].includes(String(value.match.state)) &&
      strings(value.match.reasons))) && isBlueprint(value);
}

/** Check lifecycle state without accepting any local file contents. */
export function isBlueprintLifecycle(value: unknown): value is BlueprintLifecycleStatus {
  const semver = /^\d+\.\d+\.\d+$/;
  return record(value) && typeof value.imported === "boolean" &&
    (value.path === null || typeof value.path === "string") &&
    (value.source_url === null || typeof value.source_url === "string") &&
    (value.installed_version === null || (typeof value.installed_version === "string" && semver.test(value.installed_version))) &&
    (value.available_version === null || (typeof value.available_version === "string" && semver.test(value.available_version))) &&
    typeof value.update_available === "boolean" &&
    typeof value.remove_in_settings === "boolean";
}

/** Verify the plan to be confirmed for a Blueprint operation. */
export function isBlueprintPlan(value: unknown): value is BlueprintPlan {
  const semver = /^\d+\.\d+\.\d+$/;
  return record(value) && typeof value.plan_id === "string" && /^[a-f0-9]{32}$/.test(value.plan_id) &&
    ["install", "update", "restore", "remove"].includes(String(value.action)) &&
    (value.version === null || (typeof value.version === "string" && semver.test(value.version)));
}

/** Check the operation outcome before updating the installed status. */
export function isBlueprintResult(value: unknown): value is { state: string; error: string | null } {
  return record(value) && typeof value.state === "string" &&
    ["succeeded", "failed", "recovery_required"].includes(value.state) &&
    (value.error === null || typeof value.error === "string");
}

export function isInstalledBlueprints(value: unknown): value is { items: InstalledBlueprint[] } {
  return record(value) && Array.isArray(value.items) && value.items.length <= 33 &&
    value.items.every((item) => record(item) && typeof item.extension_id === "string" &&
      (item.imported === undefined || typeof item.imported === "boolean"));
}

/** Read a machine-safe HA error code without displaying native error text. */
export function errorCode(value: unknown): string | undefined {
  return record(value) && typeof value.code === "string" ? value.code : undefined;
}

/** Navigate inside HA Settings using the same history + location-changed hand-off. */
export function openHaPath(path: string): void {
  window.history.pushState(null, "", path);
  window.dispatchEvent(new CustomEvent("location-changed", {
    detail: { replace: false },
    bubbles: true,
    composed: true,
  }));
}

/** Open Settings → Blueprints import dialog with the catalog URL already filled. */
export function openHaBlueprintImport(url: string): void {
  openHaPath(`/config/blueprint/dashboard/import?blueprint_url=${encodeURIComponent(url)}`);
}

/** Link to one device registry entry, never a catalog model. */
export function haDevicePath(deviceId: string): string | null {
  return deviceId && DEVICE_ID.test(deviceId) ? `/config/devices/device/${encodeURIComponent(deviceId)}` : null;
}

/** Link to HA's Blueprint list filtered by the installed file, leaving editor setup to HA. */
export function haBlueprintsPath(path: string | null): string {
  const file = path?.trim();
  return "/config/blueprint/dashboard" + (file ? `?search=${encodeURIComponent(file)}` : "");
}

/** Request one operation and use only its validated response. */
export async function call<T>(
  hass: HomeAssistant, command: string, validate: (value: unknown) => value is T,
  data: Record<string, unknown> = {},
): Promise<T> {
  const value = await hass.callWS<unknown>({ type: "sonoff_device_hub/" + command, ...data });
  if (!validate(value)) throw new Error("format");
  return value;
}

/** Get the complete cursor-bound list or restart once on concurrent edits. */
export async function list<T>(
  hass: HomeAssistant, command: "get_overview" | "list_extensions",
  isItem: (value: unknown) => value is T, filter: Record<string, unknown> = {},
  onPage?: (page: Page<T>) => void,
): Promise<T[]> {
  for (let attempt = 0; attempt < 2; attempt += 1) {
    const collected: T[] = [];
    const tokens = new Set<string>();
    let next: string | null = null;
    let binding: string | undefined;
    try {
      do {
        const page: Page<T> = await call(hass, command, (value): value is Page<T> =>
          record(value) && Array.isArray(value.items) && value.items.length <= 100 &&
          value.items.every(isItem) && (value.next_cursor === null || typeof value.next_cursor === "string") &&
          typeof value.inventory_revision === "string" &&
          (value.catalog_revision === null || typeof value.catalog_revision === "string" ||
            Number.isSafeInteger(value.catalog_revision)),
        { ...filter, limit: 100, ...(next ? { cursor: next } : {}) });

        const revision = JSON.stringify([page.inventory_revision, page.catalog_revision]);
        if (binding !== undefined && binding !== revision) throw { code: "stale_cursor" };
        binding = revision;
        onPage?.(page);
        next = page.next_cursor;
        if (next !== null) {
          if (!page.items.length || tokens.has(next) || tokens.size >= 100) throw new Error("format");
          tokens.add(next);
        }
        collected.push(...page.items);
      } while (next);
      return collected;
    } catch (error) {
      if (attempt !== 0 || errorCode(error) !== "stale_cursor") throw error;
    }
  }
  throw new Error("format");
}

/** Read both lists with their catalog and the version check used for their badges. */
export async function getOverview(hass: HomeAssistant) {
  let catalog: Catalog | undefined;
  let revision = -1;
  // Both projections share a signed cursor, including the update generation.
  const rows = await list(hass, "get_overview",
    (row): row is Device | SupportedDevice => isDevice(row) || isSupportedDevice(row), {}, page => {
      if (!record(page) || !isCatalog(page.catalog) || page.catalog.freshness === "missing" ||
          !Number.isSafeInteger(page.update_revision)) throw new Error("invalid overview");
      catalog = page.catalog;
      revision = Number(page.update_revision);
    });
  if (!catalog) throw new Error("missing catalog");
  return { catalog, revision, devices: rows.filter(isDevice), supported: rows.filter(isSupportedDevice) };
}
