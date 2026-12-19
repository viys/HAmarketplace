import { LitElement, css, html, type PropertyValues } from "lit";

import {
  call, errorCode, isBlueprint, isBlueprintLifecycle, isBlueprintPlan, isBlueprintResult,
  isCatalog, isCatalogDeviceDetail, isDashboardCards, isDevice, isHubStatus, isInstalledBlueprints,
  isCompared, isQuirkPlan, isQuirkStatus, isSupportedDevice, list, openHaBlueprintImport,
  type Blueprint, type BlueprintLifecycleStatus, type Catalog, type CatalogDeviceDetail, type Connection,
  type DashboardCard, type Device, type HomeAssistant, type HubStatus,
  type InstalledBlueprint, type QuirkPlan, type QuirkStatus, type SupportedDevice,
} from "./api";
import { labelsFor, type Label } from "./strings";

type Page = "list" | "detail" | "cards" | "catalog" | "source";
type SourceMode = "official" | "custom" | "local" | "package";
type PackagePreview = {
  token: string; digest: string; built_at?: string; blueprints: number; quirks: number; dashboard: number;
};
type Show = "loading" | "ready" | "reconnecting" | "error";

/** Cold start: the websocket is up before this config entry exists. */
const ENTRY_WAIT_MS = 500;
const ENTRY_WAIT_LIMIT = 360;
const HUB_ROUTE = "sonoff-device-hub";

function hubRouteShown(): boolean {
  return window.location.pathname.split("/").includes(HUB_ROUTE);
}

function entryStillStarting(error: unknown): boolean {
  const code = errorCode(error);
  return code === "not_ready" || code === "unknown_command";
}

class DeviceHubPanel extends LitElement {
  static properties = {
    hass: { attribute: false },
    show: { state: true }, page: { state: true }, query: { state: true },
    homeSegment: { state: true },
    hub: { state: true }, catalog: { state: true },
    devices: { state: true }, supportedDevices: { state: true }, blueprints: { state: true },
    device: { state: true }, catalogDevice: { state: true }, catalogDetail: { state: true },
    deviceMatches: { state: true },
    blueprintStatuses: { state: true },
    announcement: { state: true }, refreshing: { state: true }, menuOpen: { state: true },
    blueprintBusy: { state: true },
    installed: { state: true },
    quirk: { state: true }, quirkPlan: { state: true }, quirkWorking: { state: true }, quirkError: { state: true },
    detailLoading: { state: true },
    cards: { state: true }, cardEntity: { state: true }, cardBusy: { state: true },
    packagePreview: { state: true },
    sourceMode: { state: true }, sourceUrl: { state: true }, sourceText: { state: true },
    sourceInstall: { state: true }, sourceBusy: { state: true }, sourceSaving: { state: true },
    sourceSavedUrl: { state: true }, sourceSavedText: { state: true },
    sourceSavedInstall: { state: true }, sourceFakeIp: { state: true }, sourceSavedFakeIp: { state: true },
  };

  declare private packagePreview?: PackagePreview;
  declare private sourceMode: SourceMode;
  declare private sourceUrl: string;
  declare private sourceSavedUrl: string;
  declare private sourceText: string;
  declare private sourceSavedText: string;
  declare private sourceInstall: boolean;
  declare private sourceSavedInstall: boolean;
  declare private sourceFakeIp: boolean;
  declare private sourceSavedFakeIp: boolean;
  declare private sourceBusy: boolean;
  declare private sourceSaving: boolean;

  static styles = css`
    :host {
      --hub-surface: var(--card-background-color, var(--primary-background-color));
      --hub-edge: var(--divider-color, #8887);
      --hub-ink: var(--primary-text-color, #213040);
      --hub-secondary: var(--secondary-text-color, #5c6b79);
      --hub-accent: var(--primary-color, #1975a1);
      display: block;
      min-height: 100%;
      color: var(--hub-ink);
      background: var(--primary-background-color);
      line-height: 1.5;
    }

    main {
      box-sizing: border-box;
      width: 100%;
      max-width: min(56rem, 100%);
      margin-inline: auto;
      padding: clamp(0.85rem, 2vw, 2rem) clamp(0.85rem, 3vw, 2.5rem);
    }
    h1, h2, h3, p { margin: 0; }
    h1 { font-size: clamp(1.35rem, 2.2vw + 0.85rem, 2rem); line-height: 1.2; font-weight: 620; }
    h2 { font-size: clamp(1.05rem, 0.4vw + 1rem, 1.25rem); font-weight: 600; }
    h3 { font-size: clamp(1.1rem, 0.35vw + 1.05rem, 1.25rem); font-weight: 600; margin: 1.35rem 0 0.55rem; }
    header, .actions { display: flex; flex-wrap: wrap; gap: 0.55rem 1rem; }
    header { align-items: flex-start; justify-content: space-between; }
    .brand-text {
      display: flex;
      flex-wrap: wrap;
      align-items: baseline;
      gap: 0.2rem 0.65rem;
    }
    .actions { align-items: center; }
    .version, .muted, .summary { color: var(--hub-secondary); }
    .version { font-size: 0.95rem; font-weight: 500; }
    .summary { margin-top: 0.35rem; font-size: 0.95rem; }
    .sr-only {
      position: absolute;
      width: 1px;
      height: 1px;
      padding: 0;
      margin: -1px;
      overflow: hidden;
      clip: rect(0, 0, 0, 0);
      white-space: nowrap;
      border: 0;
    }
    .menu { position: relative; }
    .menu-toggle {
      min-width: 2.75rem;
      min-height: 2.75rem;
      padding: 0;
      display: grid;
      place-items: center;
      border: 0;
      background: transparent;
      font-size: 1.35rem;
      line-height: 1;
      letter-spacing: 0.05em;
      color: var(--hub-secondary);
    }
    .menu-toggle:hover:not(:disabled) { color: var(--hub-ink); border-color: transparent; }
    .menu-panel {
      position: absolute;
      inset-inline-end: 0;
      top: calc(100% + 0.25rem);
      z-index: 2;
      min-width: 12.5rem;
      padding: 0.35rem;
      border: 1px solid var(--hub-edge);
      border-radius: 0.55rem;
      background: var(--hub-surface);
      box-shadow: 0 0.35rem 1rem #0002;
      display: grid;
      gap: 0.15rem;
    }
    .menu-panel button {
      width: 100%;
      border: 0;
      background: transparent;
      min-height: 2.5rem;
    }
    .menu-panel button:hover:not(:disabled) { background: var(--primary-background-color, #0001); }

    button, input {
      font: inherit;
      color: inherit;
      box-sizing: border-box;
      border-radius: 0.45rem;
    }
    button {
      min-height: 2.75rem;
      padding: 0.45rem 0.75rem;
      background: var(--hub-surface);
      border: 1px solid var(--hub-edge);
      text-align: start;
      cursor: pointer;
    }
    button:hover:not(:disabled) { border-color: var(--hub-accent); }
    button:disabled { opacity: 0.6; cursor: not-allowed; }
    button.primary:disabled {
      background: var(--hub-surface);
      color: var(--hub-secondary);
      border-color: var(--hub-edge);
    }
    button.primary.is-saving:disabled {
      opacity: 1;
      cursor: progress;
      background: var(--hub-accent);
      color: var(--text-primary-color, #fff);
      border-color: var(--hub-accent);
    }
    button:focus-visible, input:focus-visible { outline: 2px solid var(--hub-accent); outline-offset: 2px; }
    button.primary {
      background: var(--hub-accent);
      color: var(--text-primary-color, #fff);
      border-color: var(--hub-accent);
    }
    button.link {
      border: 0;
      background: transparent;
      color: var(--hub-accent);
      font-size: clamp(1.05rem, 0.3vw + 1rem, 1.15rem);
      font-weight: 550;
      min-height: 2.5rem;
      padding-inline: 0;
    }

    .catalog-foot {
      margin-top: 1.75rem;
      padding-top: 0.85rem;
      border-top: 1px solid var(--hub-edge);
      font-size: 0.9rem;
      color: var(--hub-secondary);
      text-align: start;
    }
    .catalog-foot[data-state=stale], .catalog-foot[data-state=missing] {
      color: var(--warning-color, #c47817);
    }
    .notice { min-height: 1.6rem; margin-block: 0.35rem; }

    .catalog-source {
      display: grid;
      gap: 1.25rem;
      width: min(100%, 44rem);
      margin-top: 0.35rem;
      container-type: inline-size;
    }
    .catalog-source fieldset { margin: 0; padding: 0; border: 0; }
    .catalog-source legend { padding: 0; margin-bottom: 0.45rem; color: var(--hub-secondary); }
    .source-choices {
      display: grid;
      grid-template-columns: repeat(4, minmax(0, 1fr));
      border: 1px solid var(--hub-edge);
      border-radius: 0.45rem;
      overflow: hidden;
      background: var(--hub-surface);
    }
    .source-choices label {
      display: flex;
      align-items: center;
      justify-content: center;
      gap: 0.45rem;
      min-height: 2.75rem;
      margin: 0;
      padding: 0.35rem 0.75rem;
      border: 0;
      border-radius: 0;
      background: transparent;
      cursor: pointer;
      text-align: center;
    }
    .source-choices label + label { box-shadow: inset 1px 0 0 var(--hub-edge); }
    @container (max-width: 36rem) {
      .source-choices { grid-template-columns: repeat(2, minmax(0, 1fr)); }
      .source-choices label + label { box-shadow: none; }
      .source-choices label:nth-child(2n) { box-shadow: inset 1px 0 0 var(--hub-edge); }
      .source-choices label:nth-child(n + 3) { box-shadow: inset 0 1px 0 var(--hub-edge); }
      .source-choices label:nth-child(4) {
        box-shadow: inset 1px 0 0 var(--hub-edge), inset 0 1px 0 var(--hub-edge);
      }
    }
    .source-choices input { margin: 0; border-radius: 50%; accent-color: var(--hub-accent); }
    .source-choices label:has(input:checked) {
      background: var(--hub-accent);
      color: var(--text-primary-color, #fff);
    }
    .source-choices label:has(input:checked) input { accent-color: var(--text-primary-color, #fff); }
    .source-choices label:has(input:focus-visible) {
      outline: 2px solid var(--hub-accent);
      outline-offset: -2px;
    }
    .catalog-source > label { display: grid; gap: 0.45rem; }
    .catalog-source > label:has(input[type="checkbox"]) {
      display: flex;
      align-items: flex-start;
      gap: 0.65rem;
    }
    .catalog-source input[type="url"],
    .catalog-source textarea {
      width: 100%;
      font: inherit;
      color: inherit;
      box-sizing: border-box;
      border: 1px solid var(--hub-edge);
      border-radius: 0.45rem;
      background: var(--hub-surface);
      padding: 0.6rem 0.75rem;
    }
    .catalog-source input[type="url"] { min-height: 2.75rem; }
    .catalog-source textarea { min-height: 16rem; resize: vertical; line-height: 1.45; }
    .catalog-source textarea:focus-visible { outline: 2px solid var(--hub-accent); outline-offset: 2px; }
    .package-current { display: grid; gap: 0.2rem; }

    .search { margin-block: 1rem; }
    .search input {
      width: 100%;
      min-height: 2.65rem;
      border: 1px solid var(--hub-edge);
      background: var(--hub-surface);
      padding: 0.4rem 0.75rem;
    }
    .entries { list-style: none; margin: 0; padding: 0; }
    .entries li { margin-block: 0 0.55rem; }
    .entry, .card {
      width: 100%;
      display: flex;
      gap: 0.75rem 1rem;
      justify-content: space-between;
      align-items: center;
      box-sizing: border-box;
    }
    .entry { flex-wrap: nowrap; }
    .card {
      flex-wrap: wrap;
      align-items: flex-start;
      padding: clamp(0.8rem, 1.5vw, 1.05rem) clamp(0.85rem, 1.8vw, 1.15rem);
      border: 1px solid var(--hub-edge);
      border-radius: 0.6rem;
      background: var(--hub-surface);
    }
    /* Stacked dashboard/quirk/blueprint cards need a gap so borders do not touch. */
    section > .card + .card { margin-top: 0.55rem; }
    .card > div:first-child { flex: 1 1 12rem; min-width: 0; }
    .entry-body { flex: 1 1 auto; min-width: 0; }
    .entry-body b, .card b { display: block; }
    .entry-body .muted {
      display: block;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    .card-meta {
      display: flex;
      flex-wrap: wrap;
      align-items: baseline;
      gap: 0.15rem 0.75rem;
      margin-top: 0.25rem;
    }
    a.upstream {
      color: var(--hub-accent);
      text-decoration: none;
      white-space: nowrap;
    }
    a.upstream:hover { text-decoration: underline; }
    a.upstream:focus-visible { outline: 2px solid var(--hub-accent); outline-offset: 2px; }
    .entry-chevron { flex: 0 0 auto; color: var(--hub-secondary); line-height: 1; }
    .card > div:first-child, dd { min-width: 0; overflow-wrap: break-word; }
    .card pre {
      display: block;
      width: 100%;
      max-width: 100%;
      margin: 0.55rem 0 0;
      padding: 0.55rem 0.7rem;
      box-sizing: border-box;
      overflow-x: auto;
      white-space: pre;
      border-radius: 0.4rem;
      background: var(--primary-background-color, #0002);
      font: 0.85rem/1.4 ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    }
    .update { color: var(--hub-accent); font-style: normal; }
    .fixture { font-size: 0.85rem; color: var(--hub-secondary); margin-top: 0.25rem; }
    .card .actions {
      margin-top: 0.65rem;
      width: 100%;
      justify-content: flex-end;
      flex: 1 1 auto;
    }
    .card .actions button { white-space: nowrap; flex: 0 0 auto; }
    .device-hero { margin-top: 0.75rem; }
    .segmented {
      display: inline-flex;
      gap: 1.25rem;
      margin-block: 0.85rem 0.35rem;
      border: 0;
      background: transparent;
    }
    .segmented button {
      min-height: 2.5rem;
      padding: 0.15rem 0;
      border: 0;
      border-radius: 0;
      border-bottom: 2px solid transparent;
      background: transparent;
      color: var(--hub-secondary);
      font-size: clamp(1.05rem, 0.3vw + 1rem, 1.15rem);
      font-weight: 550;
    }
    .segmented button[aria-pressed="true"] {
      color: var(--hub-accent);
      border-bottom-color: var(--hub-accent);
      background: transparent;
    }

    @media (min-width: 48rem) {
      .card {
        flex-wrap: nowrap;
        align-items: center;
      }
      .card .actions {
        margin-top: 0;
        width: auto;
        flex: 0 0 auto;
        justify-content: flex-end;
      }
      .entries {
        display: grid;
        gap: 0.55rem;
      }
      .entries li { margin: 0; }
    }

    @media (max-width: 30rem) {
      .brand-text { gap: 0.1rem 0.45rem; }
      .version { font-size: 0.9rem; }
      .catalog-foot { font-size: 0.85rem; }
      .menu-toggle { min-width: 2.5rem; min-height: 2.5rem; }
    }

    @media (prefers-reduced-motion: reduce) { * { scroll-behavior: auto; } }
  `;

  declare hass?: HomeAssistant;
  declare private show: Show;
  declare private page: Page;
  declare private query: string;
  declare private homeSegment: "devices" | "supported";
  declare private hub?: HubStatus;
  declare private catalog?: Catalog;
  declare private devices: Device[];
  declare private supportedDevices: SupportedDevice[];
  declare private blueprints: Blueprint[];
  declare private device?: Device;
  declare private catalogDevice?: SupportedDevice;
  declare private catalogDetail?: CatalogDeviceDetail;
  declare private deviceMatches: Blueprint[];
  declare private blueprintStatuses: Record<string, BlueprintLifecycleStatus>;
  declare private announcement?: Label;
  declare private refreshing: boolean;
  declare private menuOpen: boolean;
  declare private blueprintBusy: boolean;
  declare private installed: InstalledBlueprint[];
  declare private quirk?: QuirkStatus;
  declare private quirkPlan?: QuirkPlan;
  declare private quirkWorking: boolean;
  declare private quirkError?: Label;
  declare private detailLoading: boolean;
  declare private cards: DashboardCard[];
  declare private cardEntity: string | null;
  declare private cardBusy: boolean;
  private connection?: Connection;
  private sequence = 0;
  private selection = 0;
  private refreshMarker = 0;

  /** Initialize reactive state through Lit accessors. */
  constructor() {
    super();
    this.show = "loading";
    this.page = "list";
    this.query = "";
    this.homeSegment = "devices";
    this.devices = [];
    this.supportedDevices = [];
    this.blueprints = [];
    this.deviceMatches = [];
    this.blueprintStatuses = {};
    this.refreshing = false;
    this.menuOpen = false;
    this.sourceMode = "official";
    this.sourceFakeIp = this.sourceSavedFakeIp = false;
    this.sourceUrl = this.sourceSavedUrl = this.sourceText = this.sourceSavedText = "";
    this.sourceInstall = this.sourceSavedInstall = this.sourceBusy = this.sourceSaving = false;
    this.blueprintBusy = false;
    this.installed = [];
    this.quirkWorking = false;
    this.detailLoading = false;
    this.cards = [];
    this.cardEntity = null;
    this.cardBusy = false;
  }

  /** True while the browser URL is already this panel, so a repeat event does not reload. */
  private hubRouteShown = false;

  /** Reload when the Hub route is shown again without recreating this element. */
  private readonly onLocation = () => {
    const shown = hubRouteShown();
    const returned = shown && !this.hubRouteShown;
    this.hubRouteShown = shown;
    if (returned && this.isConnected && this.hass) void this.load();
  };

  /** Resume listening when HA reattaches the panel. */
  connectedCallback() {
    super.connectedCallback();
    this.hubRouteShown = hubRouteShown();
    window.addEventListener("location-changed", this.onLocation);
    this.syncConnection();
  }

  /** Remove HA listeners and invalidate outstanding work. */
  disconnectedCallback() {
    window.removeEventListener("location-changed", this.onLocation);
    super.disconnectedCallback();
    this.syncConnection();
  }

  /** Rebind on connection replacement, without polling on HA state updates. */
  protected updated(changes: PropertyValues<this>) {
    if (changes.has("hass")) this.syncConnection();
  }

  /** Resolve all panel labels at one HA locale boundary. */
  private get text() {
    return labelsFor(this.hass?.locale?.language || this.hass?.language);
  }

  /** Attach to exactly one active HA connection. */
  private syncConnection() {
    const connection = this.isConnected ? this.hass?.connection : undefined;
    if (connection === this.connection) return;

    this.sequence += 1;
    this.selection += 1;
    this.refreshMarker += 1;
    this.refreshing = false;
    this.connection?.removeEventListener("ready", this.load);
    this.connection?.removeEventListener("disconnected", this.onDisconnect);
    this.connection = connection;
    connection?.addEventListener("ready", this.load);
    connection?.addEventListener("disconnected", this.onDisconnect);
    if (connection) void this.load();
  }

  /** Drop old responses and announce a connection loss without stale status. */
  private onDisconnect = () => {
    this.sequence += 1;
    this.selection += 1;
    this.refreshMarker += 1;
    this.refreshing = false;
    this.show = "reconnecting";
  };

  /** Load authenticated lists and status using bounded cursor pages. */
  private load = async () => {
    const hass = this.hass;
    if (!hass || !this.connection?.connected) {
      this.onDisconnect();
      return;
    }
    const sequence = ++this.sequence;
    this.selection += 1;
    if (this.show !== "ready") this.show = "loading";
    try {
      // Keep loading while the config entry is still starting.
      let hub: HubStatus | undefined;
      for (let attempt = 0; attempt < ENTRY_WAIT_LIMIT; attempt += 1) {
        try {
          hub = await call(hass, "get_status", isHubStatus);
          break;
        } catch (error) {
          if (!entryStillStarting(error) || attempt + 1 === ENTRY_WAIT_LIMIT) throw error;
          await new Promise((resolve) => setTimeout(resolve, ENTRY_WAIT_MS));
          if (sequence !== this.sequence || !this.connection?.connected) return;
        }
      }
      if (hub === undefined || sequence !== this.sequence) return;
      let catalog = await call(hass, "get_catalog_status", isCatalog);
      for (let count = 0; catalog.outcome === "refreshing" && count < 44; count += 1) {
        await new Promise((resolve) => setTimeout(resolve, 500));
        if (sequence !== this.sequence) return;
        catalog = await call(hass, "get_catalog_status", isCatalog);
      }
      // Home Assistant can write a Blueprint while this panel is gone. Re-read
      // installed files against the catalog already in memory before drawing.
      await call(hass, "compare_extension_updates", isCompared);
      if (sequence !== this.sequence) return;
      const [devices, supportedDevices, blueprints, installed] = await Promise.all([
        list(hass, "list_devices", isDevice),
        list(hass, "list_supported_devices", isSupportedDevice),
        list(hass, "list_extensions", isBlueprint),
        call(hass, "list_blueprint_installations", isInstalledBlueprints).catch(() => ({ items: [] })),
      ]);
      if (sequence !== this.sequence) return;
      this.hub = hub;
      this.catalog = catalog;
      this.devices = devices;
      this.supportedDevices = supportedDevices;
      this.blueprints = blueprints;
      this.installed = installed.items;
      this.quirkPlan = undefined;
      this.quirkWorking = false;
      this.quirkError = undefined;
      const selectedId = this.device?.id;
      const stayOnSource = this.page === "source";
      if (!stayOnSource) {
        this.device = undefined;
        this.catalogDevice = undefined;
        this.catalogDetail = undefined;
        this.deviceMatches = [];
        this.blueprintStatuses = {};
        this.quirk = undefined;
        this.page = "list";
      }
      this.detailLoading = false;
      this.show = "ready";
      if (!stayOnSource && selectedId) {
        const again = devices.find((item) => item.id === selectedId);
        if (again) void this.openDevice(again);
      }
    } catch {
      if (sequence === this.sequence) this.show = "error";
    }
  };

  /** Refresh the cached catalog, then read the verified browse state again. */
  private refresh = async () => {
    if (!this.hass || this.refreshing) return;
    this.menuOpen = false;
    const sequence = this.sequence;
    const marker = ++this.refreshMarker;
    this.refreshing = true;
    this.announcement = undefined;
    try {
      const status = await call(this.hass, "refresh_catalog", isCatalog);
      if (sequence !== this.sequence) return;
      if (status.safe_error === "local_catalog") {
        this.announcement = "localCatalog";
        return;
      }
      this.announcement = status.outcome === "rate_limited" ? "rateLimit" :
        status.outcome === "error" ? "refreshError" : undefined;
      await this.load();
    } catch {
      if (sequence === this.sequence) this.announcement = "refreshError";
    } finally {
      if (marker === this.refreshMarker) this.refreshing = false;
    }
  };

  /** Load the authenticated source settings as a dedicated panel page. */
  private openCatalogSource = async () => {
    this.menuOpen = false;
    if (!this.hass || this.sourceBusy) return;
    try {
      const source = await this.hass.callWS<{
        mode: SourceMode; url: string; pasted?: string; allow_install: boolean; allow_fake_ip?: boolean;
      }>({
        type: "sonoff_device_hub/get_catalog_source",
      });
      this.sourceMode = source.mode;
      this.sourceFakeIp = this.sourceSavedFakeIp = source.mode === "custom" && source.allow_fake_ip === true;
      this.sourceUrl = this.sourceSavedUrl = source.url;
      this.sourceText = this.sourceSavedText = source.pasted ?? "";
      this.sourceInstall = this.sourceSavedInstall = source.allow_install;
      this.announcement = undefined;
      this.page = "source";
    } catch {
      this.announcement = "sourceSaveError";
    }
  };

  /** Upload to the authenticated preview endpoint before showing the confirmation. */
  private async previewZip(event: Event) {
    const input = event.target as HTMLInputElement;
    const file = input.files?.[0];
    if (!file || !this.hass || this.sourceBusy) return;
    this.discardPreview();
    this.sourceBusy = true;
    this.announcement = undefined;
    try {
      // The filename is never used to determine package identity.
      const response = await this.hass.fetchWithAuth("/api/sonoff_device_hub/package", {
        method: "POST", body: file, headers: { "Content-Type": "application/zip" },
      });
      if (!response.ok) throw new Error("upload");
      this.packagePreview = await response.json();
    } catch {
      this.announcement = "packageInvalid";
    } finally {
      input.value = "";
      this.sourceBusy = false;
    }
  }

  /** Drop the administrator's uncommitted candidate when leaving the form. */
  private discardPreview() {
    const token = this.packagePreview?.token;
    this.packagePreview = undefined;
    // The server also expires abandoned previews.
    if (token) void this.hass?.callWS({ type: "sonoff_device_hub/cancel_package", token }).catch(() => {});
  }

  /** Save only after the backend validates and activates the selected source. */
  private saveCatalogSource = async (event: SubmitEvent) => {
    event.preventDefault();
    if (!this.hass || this.sourceBusy) return;
    this.sourceBusy = true;
    this.sourceSaving = true;
    this.announcement = undefined;
    try {
      await this.hass.callWS({
        type: "sonoff_device_hub/set_catalog_source", mode: this.sourceMode,
        ...(this.sourceMode === "package"
          ? this.packagePreview ? { token: this.packagePreview.token } : { digest: this.catalog?.package_digest }
          : {}),
        ...(this.sourceMode === "custom" ? { url: this.sourceUrl, allow_fake_ip: this.sourceFakeIp } : {}),
        ...(this.sourceMode === "local" && this.sourceText !== this.sourceSavedText ? { pasted: this.sourceText } : {}),
        allow_install: this.sourceInstall,
      });
      if (this.sourceMode === "custom") this.sourceSavedUrl = this.sourceUrl;
      if (this.sourceMode === "local") this.sourceSavedText = this.sourceText;
      this.sourceSavedFakeIp = this.sourceMode === "custom" && this.sourceFakeIp;
      this.sourceSavedInstall = this.sourceInstall;
      this.announcement = undefined;
      await this.load();
      this.packagePreview = undefined;
    } catch (error) {
      this.announcement = errorCode(error) === "fake_ip_blocked" ? "sourceFakeIpBlocked"
        : errorCode(error) === "package_static" ? "packageStatic"
        : errorCode(error) === "package_expired" ? "packageExpired"
        : errorCode(error) === "use_zip" ? "packageUseZip" : "sourceSaveError";
      this.discardPreview();
    } finally {
      this.sourceSaving = false;
      this.sourceBusy = false;
    }
  };

  /** Restore the saved source. Leaving the page is the back link, not Cancel. */
  private cancelSourceEdits() {
    this.announcement = undefined;
    this.discardPreview();
    const saved = this.catalog?.source_mode;
    if (saved === "official" || saved === "custom" || saved === "local" || saved === "package") {
      this.sourceMode = saved;
    }
    this.sourceUrl = this.sourceSavedUrl;
    this.sourceFakeIp = this.sourceSavedFakeIp;
    this.sourceText = this.sourceSavedText;
    this.sourceInstall = this.sourceSavedInstall;
  }

  /** Render mutually exclusive source choices and only the active input. */
  private renderCatalogSource() {
    const t = this.text;
    const preview = this.packagePreview;
    const catalog = this.catalog;
    // Display the wire second unchanged regardless of browser timezone.
    const utc = (value?: string | null) => value ? value.replace("T", " ").replace("Z", " UTC") : t.packageUnknown;
    const sameSource = this.sourceMode === catalog?.source_mode
      && (this.sourceMode !== "local" || this.sourceText === this.sourceSavedText)
      && (this.sourceMode !== "custom" || (this.sourceUrl === this.sourceSavedUrl && this.sourceFakeIp === this.sourceSavedFakeIp));
    const packageActive = sameSource && this.sourceMode === "package";
    const savedMode = catalog?.source_mode;
    const sourceDirty = !!preview || !sameSource || this.sourceInstall !== this.sourceSavedInstall;
    const reusePackage = this.sourceMode === "package" && !preview && !packageActive && !!catalog?.package_digest;
    const saveLabel = this.sourceMode === "package" ? (preview ? t.packageConfirm : t.sourceUsePackage)
      : this.sourceMode !== savedMode ? {
        official: t.sourceUseOfficial, custom: t.sourceUseCustom, local: t.sourceUseLocal,
      }[this.sourceMode] : t.sourceSave;
    return html`
      <button type="button" class="link" ?disabled=${this.sourceBusy}
        @click=${() => this.backToDevices()}>← ${t.backToDevices}</button>
      <form class="catalog-source" @submit=${this.saveCatalogSource}>
        <fieldset ?disabled=${this.sourceBusy}>
          <legend>${t.catalogSource}</legend>
          <div class="source-choices">
            ${(["official", "custom", "local", "package"] as const).map((mode) => html`
              <label><input type="radio" name="catalog-source" .value=${mode}
                .checked=${this.sourceMode === mode} @change=${() => {
                  this.discardPreview();
                  this.sourceMode = mode;
                  this.announcement = undefined;
                  this.sourceFakeIp = mode === "custom" && this.sourceUrl === this.sourceSavedUrl && this.sourceSavedFakeIp;
                  this.sourceInstall = mode === savedMode ? this.sourceSavedInstall : false;
                }}>${{ official: t.sourceOfficial, custom: t.sourceCustom, local: t.sourceLocal, package: t.sourcePackage }[mode]}</label>
            `)}
          </div>
        </fieldset>
        ${this.sourceMode === "package" && (catalog?.package_digest || catalog?.imported_at) ? html`
          <div class="package-current">
            <div class="muted">${t.packageBuilt} · ${utc(catalog?.package_built_at ?? (catalog?.source_mode === "package" ? catalog?.built_at : null))}</div>
            <div class="muted">${t.packageImported} · ${utc(catalog?.imported_at)}${catalog?.package_digest ? html` · ${catalog.package_digest.slice(0, 12)}` : ""}</div>
            ${packageActive && !catalog?.package_digest ? html`<p role="alert">${t.packageMissing}</p>` : null}
          </div>` : sameSource ? html`
          <div class="muted">${t.packageBuilt} · ${utc(catalog?.built_at)}</div>` : null}
        ${this.sourceMode === "package" ? html`
          <label>${catalog?.package_digest && !preview ? t.packageReplace : t.packageUpload}
            <input type="file" accept=".zip" ?disabled=${this.sourceBusy} @change=${this.previewZip}></label>
          ${preview ? html`<div>
            <b>${t.packageBuilt} · ${utc(preview.built_at)} · ${preview.digest.slice(0, 12)}</b>
            <p>Blueprints ${preview.blueprints} · Quirks ${preview.quirks} · Dashboard ${preview.dashboard}</p>
            <p>${t.packageWarning}</p>
          </div>` : null}` : null}
        ${this.sourceMode === "custom" ? html`<label>${t.sourceUrl}
          <input type="url" required maxlength="2048" .value=${this.sourceUrl} ?disabled=${this.sourceBusy}
            @input=${(e: Event) => {
              this.announcement = undefined;
              this.sourceUrl = (e.target as HTMLInputElement).value;
              this.sourceFakeIp = false;
              this.sourceInstall = false;
            }}>
        </label>` : null}
        ${this.sourceMode === "custom" ? html`<label>
          <input type="checkbox" .checked=${this.sourceFakeIp} ?disabled=${this.sourceBusy}
            @change=${(e: Event) => {
              this.sourceFakeIp = (e.target as HTMLInputElement).checked;
              this.announcement = undefined;
              this.sourceInstall = false;
            }}>${t.sourceFakeIp}
        </label>` : null}
        ${this.sourceMode === "local" ? html`<label>${t.sourceJson}
          <textarea rows="8" maxlength="1048576" required
            .value=${this.sourceText} @input=${(e: Event) => {
              this.sourceText = (e.target as HTMLTextAreaElement).value;
              this.sourceInstall = false;
            }}></textarea>
        </label>` : null}
        ${this.sourceMode !== "official" && this.sourceMode !== "package" && sameSource ? html`<label>
          <input type="checkbox" .checked=${this.sourceInstall}
            @change=${(e: Event) => { this.sourceInstall = (e.target as HTMLInputElement).checked; }}>${t.sourceInstall}
        </label>` : null}
        ${(sourceDirty || this.sourceSaving) && (this.sourceMode !== "package" || preview || reusePackage || this.sourceSaving) ? html`
          <div class="actions">
            <button type="submit" class="primary ${this.sourceSaving ? "is-saving" : ""}" ?disabled=${this.sourceBusy}>${this.sourceSaving ? t.sourceSaving : saveLabel}</button>
            ${this.sourceMode === "package" || this.sourceSaving ? null : html`<button type="button" ?disabled=${this.sourceBusy} @click=${() => this.cancelSourceEdits()}>${t.cancel}</button>`}
          </div>` : null}
      </form>`;
  }

  /** Request only the Hub's authenticated diagnostics, with a local Blob download. */
  private download = async () => {
    if (!this.hass) return;
    this.menuOpen = false;
    try {
      const response = await this.hass.fetchWithAuth("/api/sonoff_device_hub/diagnostics");
      if (!response.ok) throw new Error("download");
      const blob = await response.blob();
      if (blob.size > 256 * 1024 || !blob.type.includes("application/json")) throw new Error("format");
      const filename = /filename="(sonoff-device-hub-diagnostics-[0-9]{8}T[0-9]{6}Z\.json)"/
        .exec(response.headers.get("Content-Disposition") || "")?.[1];
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = filename || "sonoff-device-hub-diagnostics.json";
      anchor.click();
      setTimeout(() => URL.revokeObjectURL(url), 0);
    } catch {
      this.announcement = "downloadError";
    }
  };

  /** Leave Catalog source for the My Devices list. */
  private backToDevices() {
    this.discardPreview();
    this.homeSegment = "devices";
    void this.backToList();
  }

  /** Return to the searchable list without clearing the current filter. */
  private async backToList() {
    const selection = ++this.selection;
    this.page = "list";
    this.device = undefined;
    this.catalogDevice = undefined;
    this.catalogDetail = undefined;
    this.deviceMatches = [];
    this.blueprintStatuses = {};
    this.blueprintBusy = false;
    this.quirk = undefined;
    this.quirkPlan = undefined;
    this.quirkWorking = false;
    this.quirkError = undefined;
    this.detailLoading = false;
    this.announcement = undefined;
    // Detail reads installed files directly. The list badges do not, so compare first.
    const hass = this.hass;
    if (!hass || !this.connection?.connected) return;
    try {
      await call(hass, "compare_extension_updates", isCompared);
      if (selection !== this.selection) return;
      const [devices, supported] = await Promise.all([
        list(hass, "list_devices", isDevice),
        list(hass, "list_supported_devices", isSupportedDevice),
      ]);
      if (selection !== this.selection) return;
      this.devices = devices;
      this.supportedDevices = supported;
    } catch {
      if (selection === this.selection) this.announcement = "error";
    }
  }

  /** Return from catalog detail to the Supported segment. */
  private backToSupported() {
    this.homeSegment = "supported";
    this.backToList();
  }

  /** Format installed/available SemVer for list and detail rows. */
  private formatVersions(
    installed: string | null | undefined, available: string | null | undefined, update: boolean,
  ) {
    if (update && installed && available) return `${installed} -> ${available}`;
    return installed ?? available ?? null;
  }

  /** Hide a GitHub tag that only repeats the SemVer already shown. */
  private releaseTag(tag: string | null, version: string | null) {
    if (!tag) return null;
    if (!version) return tag;
    const bare = tag.startsWith("v") ? tag.slice(1) : tag;
    return version.split(" -> ").some((part) => part === tag || part === bare) ? null : tag;
  }

  /** Open a managed device and load only its applicable blueprints and quirk. */
  private async openDevice(device: Device) {
    if (!this.hass) return;
    const selection = ++this.selection;
    this.page = "detail";
    this.device = device;
    this.catalogDevice = undefined;
    this.catalogDetail = undefined;
    this.cards = [];
    this.cardEntity = null;
    this.deviceMatches = [];
    this.blueprintStatuses = {};
    this.blueprintBusy = false;
    this.quirk = undefined;
    this.quirkPlan = undefined;
    this.quirkError = undefined;
    this.detailLoading = true;
    this.announcement = undefined;
    try {
      const [matches] = await Promise.all([
        list(this.hass, "list_extensions", isBlueprint, { device_id: device.id }),
        this.loadDashboardCards(selection).catch(() => {}),
      ]);
      if (selection !== this.selection) return;
      this.deviceMatches = matches;
      const statuses: Record<string, BlueprintLifecycleStatus> = {};
      await Promise.all(matches.filter((item) => !item.test_only).map(async (item) => {
        try {
          statuses[item.id] = await call(this.hass!, "get_blueprint_lifecycle", isBlueprintLifecycle, {
            extension_id: item.id,
          });
        } catch {
          /* keep card without actions when lifecycle is unavailable */
        }
      }));
      if (selection !== this.selection) return;
      this.blueprintStatuses = statuses;
      const quirks = await call(this.hass, "get_quirk", isQuirkStatus, { device_id: device.id })
        .catch(() => ({ quirk: null }));
      if (selection !== this.selection) return;
      // Quirks are model-global; accept status even when device_id is the journal key.
      this.quirk = quirks.quirk ?? undefined;
    } catch (error) {
      if (selection === this.selection) {
        this.announcement = "error";
        if (errorCode(error) === "not_found") await this.load();
      }
    } finally {
      if (selection === this.selection) this.detailLoading = false;
    }
  }

  /** Open a Supported catalog model and load model-scoped blueprints, quirks, and cards. */
  private async openCatalogDevice(row: SupportedDevice) {
    if (!this.hass) return;
    const selection = ++this.selection;
    this.page = "catalog";
    this.catalogDevice = row;
    this.catalogDetail = undefined;
    this.device = undefined;
    this.cards = [];
    this.cardEntity = null;
    this.deviceMatches = [];
    this.blueprintStatuses = {};
    this.blueprintBusy = false;
    this.quirk = undefined;
    this.quirkPlan = undefined;
    this.quirkError = undefined;
    this.detailLoading = true;
    this.announcement = undefined;
    try {
      const detail = await call(this.hass, "get_catalog_device", isCatalogDeviceDetail, {
        catalog_device_id: row.id,
      });
      if (selection !== this.selection) return;
      this.catalogDetail = detail;
      this.deviceMatches = detail.blueprints.map((item) => ({
        id: item.id,
        name: item.name,
        models: [detail.model],
        publisher: "",
        repository: "",
        test_only: item.test_only,
        selection: { version: null, state: "available" as const },
      }));
      const statuses: Record<string, BlueprintLifecycleStatus> = {};
      await Promise.all(detail.blueprints.filter((item) => !item.test_only).map(async (item) => {
        try {
          statuses[item.id] = await call(this.hass!, "get_blueprint_lifecycle", isBlueprintLifecycle, {
            extension_id: item.id,
          });
        } catch {
          /* keep card without actions when lifecycle is unavailable */
        }
      }));
      if (selection !== this.selection) return;
      this.blueprintStatuses = statuses;
      await this.loadDashboardCards(selection).catch(() => {});
      if (selection !== this.selection) return;
      if (detail.quirks.length) {
        const quirks = await call(this.hass, "get_quirk", isQuirkStatus, {
          extension_id: detail.quirks[0].id,
        }).catch(() => ({ quirk: null }));
        if (selection !== this.selection) return;
        this.quirk = quirks.quirk ?? undefined;
      }
    } catch (error) {
      if (selection === this.selection) {
        this.announcement = "error";
        if (errorCode(error) === "not_found") await this.load();
      }
    } finally {
      if (selection === this.selection) this.detailLoading = false;
    }
  }

  /** Read applicable cards, catalog-model cards, or Hub-owned installations. */
  private async loadDashboardCards(selection = this.selection) {
    if (!this.hass) return;
    const filter = this.page === "catalog" && this.catalogDevice
      ? { catalog_device_id: this.catalogDevice.id }
      : this.page === "detail" && this.device
        ? { device_id: this.device.id }
        : {};
    const result = await call(this.hass, "list_dashboard_cards", isDashboardCards, filter);
    if (selection === this.selection) {
      this.cards = result.items;
      this.cardEntity = result.entity;
    }
  }

  /** Recover an installation even after its device or catalog binding is gone. */
  private async showInstalledCards() {
    this.menuOpen = false;
    this.page = "cards";
    this.cards = [];
    this.cardEntity = null;
    const selection = ++this.selection;
    try {
      await this.loadDashboardCards(selection);
    } catch {
      if (this.selection === selection) this.announcement = "cardFailed";
    }
  }

  /** Confirm the exact version displayed and reload the current card state. */
  private async changeDashboardCard(card: DashboardCard, remove: boolean) {
    if (!this.hass || this.cardBusy) return;
    const deviceId = this.page === "detail" ? this.device?.id : undefined;
    const catalogDeviceId = this.page === "catalog" ? this.catalogDevice?.id : undefined;
    // Confirm the displayed release, including third-party updates from the catalog.
    const semverUpdate = !!card.update_available && card.owned;
    const canInstall = !remove && (
      card.state === "available" || semverUpdate || (this.catalog?.source_mode === "package" && card.owned && card.state === "installed" && card.installed_tag === card.candidate_tag)
      || (!!card.candidate_digest && card.state === "installed" && card.owned)
    ) && card.installable !== false && !this.catalog?.local_preview;
    if (!remove && !canInstall) return;
    if (!remove && !deviceId && !catalogDeviceId) return;
    const action = remove ? this.text.quirkRemove : card.state === "installed"
      ? this.text.quirkUpdate : this.text.quirkInstall;
    if (!window.confirm(`${action} ${card.title} ${remove ? "" : card.candidate_tag ?? ""}?`)) return;
    const selection = this.selection;
    this.cardBusy = true;
    this.announcement = undefined;
    try {
      await this.hass.callWS(remove
        ? { type: "sonoff_device_hub/remove_dashboard_card", card_id: card.id }
        : {
          type: "sonoff_device_hub/install_dashboard_card", card_id: card.id,
          ...(card.candidate_digest ? { sha256: card.candidate_digest } : {}),
          ...(card.candidate_key ? { selection: card.candidate_key } : {}),
          ...(catalogDeviceId ? { catalog_device_id: catalogDeviceId } : { device_id: deviceId }),
        });
    } catch {
      if (this.selection === selection) this.announcement = "cardFailed";
    } finally {
      if (this.selection === selection) {
        await this.loadDashboardCards(selection).catch(() => { this.announcement = "cardFailed"; });
      }
      this.cardBusy = false;
    }
  }

  /** Use the same actions and status in device, catalog, and installed-card views. */
  private renderDashboardCards() {
    if (!this.cards.length) return null;
    const t = this.text;
    return html`<section aria-label=${t.dashboardCards}>
      <h3>${t.dashboardCards}</h3>
      ${this.cards.map((card) => {
        const integrations = this.page === "catalog"
          ? this.catalogDetail?.dashboard.find((item) => item.id === card.id)?.integrations
          : undefined;
        const version = this.formatVersions(
          card.installed_version, card.available_version, !!card.update_available,
        );
        const tag = card.source === "github_release"
          ? this.releaseTag(card.installed_tag ?? card.candidate_tag, version) : null;
        return html`<article class="card">
        <div>
          <b>${card.title}</b>
          <div class="card-meta">
            ${integrations?.length ? html`
              <span class="muted">${integrations.map((item) => item.toUpperCase()).join(" · ")}</span>
            ` : null}
            ${version ? html`<span class="muted">${version}</span>` : null}
            ${tag ? html`<span class="muted">${tag}</span>` : null}
            ${card.source === "github_release" && card.repository ? html`
              <a class="upstream" href=${`https://github.com/${card.repository}`}
                target="_blank" rel="noopener noreferrer">${card.repository}</a>
            ` : null}
          </div>
          ${card.state === "external" ? html`<p>${t.cardExternal}</p>` : null}
          ${card.state === "conflict" ? html`<p>${t.cardConflict}</p>` : null}
          ${card.withdrawn ? html`<p>${t.cardWithdrawn}</p>` : null}
          ${card.state === "yaml_pending" ? html`
            ${card.previous_url ? html`<p>${t.cardYamlRemove} <code>${card.previous_url}</code></p>` : null}
            ${card.resource_url ? html`<p>${t.cardYamlAdd}</p><pre>${`- url: ${card.resource_url}\n  type: module`}</pre>` : null}
          ` : null}
          ${card.state === "installed" ? html`
            <p>${t.cardSetup}
              <a class="upstream" href="https://www.home-assistant.io/dashboards/cards/#adding-cards-to-your-dashboard"
                target="_blank" rel="noopener noreferrer">${t.cardSetupDocs}</a>
            </p>
          ` : null}
        </div>
        <div class="actions">
          ${card.state === "yaml_pending" ? html`
            <button @click=${() => this.loadDashboardCards()}>
              ${t.retry}
            </button>` : null}
          ${(this.page === "detail" || this.page === "catalog") && card.state === "available"
            && card.installable !== false && !this.catalog?.local_preview ? html`
            <button class="primary" ?disabled=${this.cardBusy} @click=${() => this.changeDashboardCard(card, false)}>
              ${t.quirkInstall}
            </button>` : null}
          ${(this.page === "detail" || this.page === "catalog")
            && card.state === "installed" && card.owned && !card.withdrawn
            && card.installable !== false && !this.catalog?.local_preview
            && (card.candidate_digest || card.update_available || (this.catalog?.source_mode === "package" && card.installed_tag === card.candidate_tag)) ? html`
            <button class="primary" ?disabled=${this.cardBusy} @click=${() => this.changeDashboardCard(card, false)}>
              ${this.catalog?.source_mode === "package" && !card.update_available ? t.reinstall : t.quirkUpdate}
            </button>` : null}
          ${card.owned && card.state !== "yaml_pending" ? html`
            <button ?disabled=${this.cardBusy} @click=${() => this.changeDashboardCard(card, true)}>
              ${t.quirkRemove}
            </button>` : null}
        </div>
      </article>`;
      })}
    </section>`;
  }

  /** Confirm install, update, and removal in the same browser dialog. */
  private async changeQuirk(action: "install" | "update" | "remove" | "confirm") {
    if (!this.hass || !this.quirk || this.quirkWorking) return;
    if (this.page !== "catalog" && !this.device) return;
    const stagedVersion = action === "install" || action === "update" ? this.quirk.available_version : null;
    const versionLabel = stagedVersion ? ` ${stagedVersion}` : "";
    if (action === "install" && !window.confirm(
      `${this.text.quirkInstallFor} ${this.quirk.device_model}${versionLabel}?`,
    )) return;
    if (action === "update" && !window.confirm(
      `${this.text.quirkUpdateFor} ${this.quirk.device_model}${versionLabel}?`,
    )) return;
    if (action === "remove" && !window.confirm(`${this.text.quirkRemoveFor} ${this.quirk.device_model}?`)) return;
    const selection = this.selection;
    let plan = this.quirkPlan;
    const scope = this.page === "catalog"
      ? { extension_id: this.quirk.extension_id }
      : { device_id: this.device!.id };
    this.quirkWorking = true;
    this.quirkError = undefined;
    try {
      if (action !== "confirm") {
        plan = await call(this.hass, "prepare_quirk", isQuirkPlan, {
          action, ...scope,
        });
        if (selection !== this.selection) return;
        if (plan.action !== action || (stagedVersion && plan.version !== stagedVersion)) throw new Error("format");
        // Display the exact backup from preflight before allowing any file change.
        if ((action === "install" || action === "update") && plan.backup) {
          if (!window.confirm(`${this.text.quirkBackup} ${plan.backup.source} → ${plan.backup.destination}?`)) return;
        }
      }
      if (!plan) return;
      const response = await call(this.hass, "approve_quirk", isQuirkStatus, {
        plan_id: plan.plan_id, ...scope,
      });
      if (selection !== this.selection) return;
      this.quirk = response.quirk ?? undefined;
      this.quirkPlan = undefined;
    } catch (error) {
      if (selection === this.selection) {
        this.quirkPlan = undefined;
        const code = errorCode(error);
        this.quirkError = code === "custom_quirk_conflict" || code === "built_in_quirk_conflict" ? "quirkConflict" :
          code === "quirks_restart_required" ? "quirkRestartRequired" :
          code === "quirks_config_unavailable" ? "quirkConfigUnavailable" :
          "quirkFailed";
      }
    } finally {
      if (selection === this.selection) this.quirkWorking = false;
    }
  }

  /** Hand off to HA's official import dialog (Import or Override / re-import) with catalog URL prefilled. */
  private async openOfficialImport(extensionId: string) {
    const url = this.blueprintStatuses[extensionId]?.source_url;
    if (!url || this.blueprintBusy) return;
    this.announcement = undefined;
    try {
      if (this.catalog?.source_mode === "package") {
        const result = await this.hass?.callWS<{url: string}>({
          type: "sonoff_device_hub/package_blueprint", extension_id: extensionId, digest: this.catalog.package_digest,
        });
        if (result?.url !== url) throw new Error("source changed");
      }
      openHaBlueprintImport(url);
    } catch {
      this.announcement = this.catalog?.source_mode === "package" ? "packageStatic" : "blueprintImportFailed";
    }
  }

  /** Confirm deletion and refresh the target's local Blueprint status. */
  private async deleteBlueprint(item: Blueprint) {
    const hass = this.hass;
    if (!hass || this.blueprintBusy || !window.confirm(`${this.text.blueprintRemove} ${item.name}?`)) return;
    const selection = this.selection;
    this.blueprintBusy = true;
    this.announcement = undefined;
    try {
      const plan = await call(hass, "prepare_blueprint", isBlueprintPlan, {
        action: "remove", extension_id: item.id,
      });
      if (selection !== this.selection) return;
      if (plan.action !== "remove") throw new Error("format");
      // Each plan has its own server-generated ID, which also makes retries idempotent.
      const result = await call(hass, "approve_blueprint", isBlueprintResult, {
        plan_id: plan.plan_id, idempotency_key: plan.plan_id,
      });
      if (selection !== this.selection) return;
      if (result.state !== "succeeded") {
        this.announcement = result.error === "blueprint_in_use" ? "blueprintInUse" : "blueprintFailed";
        return;
      }
      this.installed = this.installed.filter((row) => row.extension_id !== item.id);
      const status = await call(hass, "get_blueprint_lifecycle", isBlueprintLifecycle, {
        extension_id: item.id,
      });
      if (selection === this.selection) this.blueprintStatuses = { ...this.blueprintStatuses, [item.id]: status };
    } catch (error) {
      if (selection === this.selection) {
        this.announcement = errorCode(error) === "blueprint_in_use" ? "blueprintInUse" : "blueprintFailed";
      }
    } finally {
      if (selection === this.selection) this.blueprintBusy = false;
    }
  }

  /** Format catalog dates in English. */
  private date(value: string | null) {
    if (!value) return this.text.notAvailable;
    return new Date(value).toLocaleString("en");
  }

  /**
   * Import / Update → official import page (Override when present).
   * Delete → confirm and remove through the Hub lifecycle.
   */
  private renderBlueprints() {
    const t = this.text;
    if (!this.deviceMatches.length) return null;
    return html`
      <section aria-label=${t.blueprints}>
        <h3>${t.blueprints}</h3>
        <ul class="entries">${this.deviceMatches.map((item) => {
          const status = this.blueprintStatuses[item.id];
          const imported = status?.imported ?? this.installed.some((row) => row.extension_id === item.id);
          const canOpenOfficial = !item.test_only && !!status?.source_url && !this.catalog?.local_preview;
          const versions = status ? this.formatVersions(
            status.installed_version, status.available_version, status.update_available,
          ) : null;
          return html`<li class="card">
            <span>
              <b>${item.name}</b>
              <span class="muted">${imported ? t.installed : t.blueprintNotImported}</span>
              ${versions ? html`<span class="muted">${versions}</span>` : null}
              ${item.test_only ? html`<div class="fixture">${t.synthetic}</div>` : null}
            </span>
            <div class="actions">
              ${!imported && canOpenOfficial ? html`
                <button class="primary" ?disabled=${this.blueprintBusy}
                  @click=${() => this.openOfficialImport(item.id)}>${t.import}</button>` : null}
              ${imported && (status?.update_available || this.catalog?.source_mode === "package") && canOpenOfficial ? html`
                <button class="primary" ?disabled=${this.blueprintBusy}
                  @click=${() => this.openOfficialImport(item.id)}>${t.blueprintReimport}</button>` : null}
              ${imported && !item.test_only ? html`
                <button ?disabled=${this.blueprintBusy}
                  @click=${() => this.deleteBlueprint(item)}>${t.blueprintRemove}</button>` : null}
            </div>
          </li>`;
        })}</ul>
      </section>
    `;
  }

  /** Quirk card for the selected device or catalog model — Install / Update / Uninstall. */
  private renderQuirkSection() {
    const item = this.quirk;
    if (!item) return null;
    // Catalog installs have no HA device; My Devices quirks are model-global too.
    if (this.page !== "catalog" && !this.device) return null;
    const t = this.text;
    const plan = this.quirkPlan;
    const canStage = item.state === "idle" && !plan;
    const present = !!item.installed_version;
    const titles = { install: t.quirkInstall, update: t.quirkUpdate, remove: t.quirkRemove };
    const message = this.quirkError ? t[this.quirkError] :
      item.state === "recovery_required" ? t.quirkRecovery :
      item.state === "busy" ? t.quirkBusy :
      item.legacy_installed ? t.quirkLegacy : "";
    return html`
      <section aria-label=${t.quirks}>
        <h3>${t.quirks}</h3>
        <div class="card">
          <span>
            <b>${present ? t.quirkInstalled : t.quirkNotInstalled}</b>
            ${this.formatVersions(item.installed_version, item.available_version, item.update_available)
              ? html`<span class="muted">${this.formatVersions(item.installed_version, item.available_version, item.update_available)}</span>` : null}
            ${item.update_available ? html`<span class="muted update">${t.updateAvailable}</span>` : null}
            ${message ? html`<p role="status" class="notice">${message}</p>` : null}
          </span>
          <div class="actions">
            ${canStage && !present && !this.catalog?.local_preview ?
              html`<button class="primary" ?disabled=${this.quirkWorking}
                @click=${() => this.changeQuirk("install")}>${t.quirkInstall}</button>` : null}
            ${canStage && present && (item.update_available || (this.catalog?.source_mode === "package" && item.installed_version === item.available_version)) && !this.catalog?.local_preview ?
              html`<button class="primary" ?disabled=${this.quirkWorking}
                @click=${() => this.changeQuirk("update")}>${item.update_available ? t.quirkUpdate : t.reinstall}</button>` : null}
            ${canStage && present ?
              html`<button ?disabled=${this.quirkWorking}
                @click=${() => this.changeQuirk("remove")}>${t.quirkRemove}</button>` : null}
          </div>
          ${plan ? html`
            <aside class="actions">
              <strong>${titles[plan.action]}</strong>
              ${plan.restart_required && plan.action !== "remove" ? html`<span>${t.quirkApplyRestart}</span>` : null}
              ${plan.backup ? html`<span>${t.quirkBackup} ${plan.backup.source} → ${plan.backup.destination}</span>` : null}
              <button class="primary" ?disabled=${this.quirkWorking}
                @click=${() => this.changeQuirk("confirm")}>${t.approve}</button>
              <button ?disabled=${this.quirkWorking}
                @click=${() => { this.quirkPlan = undefined; }}>${t.cancel}</button>
            </aside>
          ` : null}
        </div>
      </section>
    `;
  }

  /** Device detail: nonempty Blueprint / Quirk sections only. */
  private renderDetail() {
    const t = this.text;
    const device = this.device;
    if (!device) return null;
    return html`
      <button class="link" @click=${() => this.backToList()}>← ${t.backToDevices}</button>
      <div class="card device-hero">
        <div>
          <h2>${device.name}</h2>
          <p class="muted">${device.model ?? t.unknown} · ${device.integration.toUpperCase()}</p>
        </div>
      </div>
      ${this.detailLoading ? html`<p class="muted">${t.loading}</p>` : html`
        ${this.renderBlueprints()}
        ${this.renderQuirkSection()}
        ${this.renderDashboardCards()}
        ${!this.deviceMatches.length && !this.quirk && !this.cards.length ?
          html`<p class="muted">${t.noDevices}</p>` : null}
      `}
    `;
  }

  /** Catalog-model detail: blueprints, quirks, and cards without an HA device. */
  private renderCatalogDetail() {
    const t = this.text;
    const detail = this.catalogDetail;
    const row = this.catalogDevice;
    if (!row && !detail) return null;
    const model = detail?.model ?? row!.model;
    const manufacturer = detail?.manufacturer ?? row!.manufacturer;
    const integrations = detail?.integrations ?? row!.integrations;
    return html`
      <button class="link" @click=${() => this.backToSupported()}>← ${t.backToSupported}</button>
      <div class="card device-hero">
        <div>
          <h2>${model}</h2>
          <p class="muted">${manufacturer} · ${integrations.map((item) => item.toUpperCase()).join(" · ")}</p>
        </div>
      </div>
      ${this.detailLoading ? html`<p class="muted">${t.loading}</p>` : html`
        ${this.renderBlueprints()}
        ${this.renderQuirkSection()}
        ${this.renderDashboardCards()}
        ${!this.deviceMatches.length && !this.quirk && !this.cards.length ?
          html`<p class="muted">${t.noSupported}</p>` : null}
      `}
    `;
  }

  /** Searchable My Devices / Supported home with a segmented control. */
  private renderList() {
    const t = this.text;
    const term = this.query.trim().toLowerCase();
    const supported = this.homeSegment === "supported";
    const deviceRows = this.devices.filter((item) =>
      [item.name, item.model ?? ""].some((text) => text.toLowerCase().includes(term)));
    const supportedRows = this.supportedDevices.filter((item) =>
      [item.model, item.manufacturer].some((text) => text.toLowerCase().includes(term)));
    const updates = (supported ? this.supportedDevices : this.devices).filter((item) => item.update_available).length;
    return html`
      <div class="segmented" role="group" aria-label=${t.title}>
        <button type="button" aria-pressed=${supported ? "false" : "true"}
          @click=${() => { this.homeSegment = "devices"; }}>${t.devices}</button>
        <button type="button" aria-pressed=${supported ? "true" : "false"}
          @click=${() => { this.homeSegment = "supported"; }}>${t.supported}</button>
      </div>
      ${supported ? html`
        <p class="summary">${this.supportedDevices.length} ${t.supportedSummary}${updates ?
          html` · <span class="update">${updates} ${t.updatesSummary}</span>` : null}</p>
        <div class="search">
          <label class="sr-only" for="query">${t.deviceSearch}</label>
          <input id="query" type="search" .value=${this.query} placeholder=${t.deviceSearch}
            @input=${(event: InputEvent) => { this.query = (event.target as HTMLInputElement).value; }}>
        </div>
        ${supportedRows.length ? html`<ul class="entries">${supportedRows.map((item) => html`
          <li><button class="entry card" @click=${() => this.openCatalogDevice(item)}>
            <span class="entry-body">
              <b>${item.model}</b>
              <span class="muted">${item.extension_count} ${t.extensionCount}${item.matched_count ?
                html` · ${t.inHome}: ${item.matched_count}` : null}${item.update_available ?
                html` · <span class="update">${t.updateAvailable}</span>` : null}</span>
            </span>
            <span class="entry-chevron" aria-hidden="true">›</span>
          </button></li>`)}</ul>` : html`<p>${term ? t.noSearch : t.noSupported}</p>`}
      ` : html`
        <p class="summary">${this.devices.length} ${t.deviceSummary}${updates ?
          html` · <span class="update">${updates} ${t.updatesSummary}</span>` : null}</p>
        <div class="search">
          <label class="sr-only" for="query">${t.deviceSearch}</label>
          <input id="query" type="search" .value=${this.query} placeholder=${t.deviceSearch}
            @input=${(event: InputEvent) => { this.query = (event.target as HTMLInputElement).value; }}>
        </div>
        ${deviceRows.length ? html`<ul class="entries">${deviceRows.map((item) => html`
          <li><button class="entry card" @click=${() => this.openDevice(item)}>
            <span class="entry-body">
              <b>${item.name}</b>
              <span class="muted">${item.model ?? t.unknown} · ${item.integration.toUpperCase()}</span>
              <span class="muted">${item.compatible_count} ${t.extensionCount}${item.update_available ?
                html` · <span class="update">${t.updateAvailable}</span>` : null}</span>
            </span>
            <span class="entry-chevron" aria-hidden="true">›</span>
          </button></li>`)}</ul>` : html`<p>${term ? t.noSearch : t.noDevices}</p>`}
      `}
    `;
  }

  /** Render product views in the single Hub route. */
  render() {
    const t = this.text;
    const catalog = this.catalog;
    return html`
      <main>
        <header>
          <div class="brand-text">
            <h1>${t.title}</h1>
            ${this.hub && this.show === "ready" ?
              html`<span class="version">v${this.hub.app_version}</span>` : null}
          </div>
          ${this.show === "ready" ? html`
            <div class="menu">
              <button class="menu-toggle" type="button" aria-haspopup="menu"
                aria-expanded=${this.menuOpen ? "true" : "false"}
                aria-label=${t.moreActions}
                @click=${() => { this.menuOpen = !this.menuOpen; }}>⋮</button>
              ${this.menuOpen ? html`
                <div class="menu-panel" role="menu">
                  <button role="menuitem" type="button" ?disabled=${this.refreshing}
                    @click=${this.refresh}>${t.refresh}</button>
                  <button role="menuitem" type="button" @click=${this.openCatalogSource}>${t.catalogSource}</button>
                  <button role="menuitem" type="button" @click=${this.download}>${t.download}</button>
                  <button role="menuitem" type="button" @click=${this.showInstalledCards}>${t.installedCards}</button>
                </div>
              ` : null}
            </div>
          ` : null}
        </header>
        <div role="status" class="notice">
          ${this.show !== "ready" ? t[this.show] :
            this.refreshing ? t.refreshing : this.announcement ? t[this.announcement] : ""}
          ${this.announcement === "localCatalog" ? html`<button class="link" @click=${this.openCatalogSource}>${t.updateLocalCatalog}</button>` : null}
        </div>
        ${this.show === "error" ? html`<button @click=${this.load}>${t.retry}</button>` : null}
        ${this.show === "ready" && catalog ? html`
          ${this.page === "source" ? this.renderCatalogSource() : this.page === "cards" ? html`
            <button class="link" @click=${() => this.backToList()}>← ${t.backToDevices}</button>
            ${this.renderDashboardCards() ?? html`<p>${t.noCards}</p>`}
          ` : this.page === "detail" ? this.renderDetail()
            : this.page === "catalog" ? this.renderCatalogDetail()
            : this.renderList()}
          <footer class="catalog-foot" data-state=${catalog.freshness} aria-live="polite">
            ${t[catalog.freshness]}
            ${catalog.last_checked_at ? html` · ${this.date(catalog.last_checked_at)}` : null}
            ${catalog.safe_error ? html` · ${t.freshnessError}` : null}
            ${this.blueprints.some((item) => item.test_only) ? html` · ${t.synthetic}` : null}
          </footer>
        ` : null}
      </main>
    `;
  }
}

if (!customElements.get("sonoff-device-hub")) {
  customElements.define("sonoff-device-hub", DeviceHubPanel);
}
