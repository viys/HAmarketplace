import { LitElement, html, nothing, type PropertyValues } from "lit";
import { html as staticHtml } from "lit/static-html.js";

import {
  call, errorCode, isBlueprint, isBlueprintLifecycle, isBlueprintPlan, isBlueprintResult,
  getOverview, isCatalogDeviceDetail, isDashboardCards,
  isCompared, isQuirkApproval, isQuirkPlan, isQuirkStatus, isSeen, list, openHaBlueprintImport, openHaPath,
  type Blueprint, type BlueprintLifecycleStatus, type Catalog, type CatalogDeviceDetail, type Connection,
  type DashboardCard, type Device, type HomeAssistant, type NewExtension,
  type QuirkAction, type QuirkStatus, type SupportedDevice,
} from "./api";
import {
  hubHref, hubRouteShown, newHubRecordId, parentHubPage, parseHubSearch, readHubRecord,
  sameHubPage, writeHubHistory, type HubPage, type HubRecord,
} from "./hub-route";
import { formatLabel, labelsFor, type Label } from "./strings";
import { panelStyles } from "./panel-styles";
import {
  DEFAULT_DEVICE_FILTERS, action, catalogLabel, nativeMenu,
  type DeviceFilters, type PackagePreview, type Page, type Show, type SourceMode,
} from "./panel-controls";
import { canUpdateCard } from "./hub-cards";
import "./hub-app-bar";
import "./hub-device-list";
import "./hub-device-detail";
import "./hub-installed-cards";
import "./hub-catalog-source";

/** Cold start: the websocket is up before this config entry exists. */
const ENTRY_WAIT_MS = 500;
const ENTRY_WAIT_LIMIT = 360;
// Keep decoded artwork for the same session, so a recreated panel can draw it at once.
const sessionImages = new WeakMap<Connection, Map<string, string>>();

function entryStillStarting(error: unknown): boolean {
  const code = errorCode(error);
  return code === "not_ready" || code === "unknown_command";
}

class DeviceHubPanel extends LitElement {
  static properties = {
    hass: { attribute: false }, narrow: { attribute: false }, scrolled: { state: true },
    show: { state: true }, page: { state: true }, homeSegment: { state: true },
    deviceFilters: { state: true }, supportedQuery: { state: true }, catalogModelsOpen: { state: true },
    catalog: { state: true },
    devices: { state: true }, supportedDevices: { state: true }, checkingUpdates: { state: true },
    device: { state: true }, catalogDevice: { state: true }, catalogDetail: { state: true },
    deviceMatches: { state: true },
    blueprintStatuses: { state: true },
    announcement: { state: true }, menuOpen: { state: true },
    blueprintBusy: { state: true },
    quirk: { state: true }, quirkRestart: { state: true }, quirkWorking: { state: true }, quirkError: { state: true },
    detailLoading: { state: true },
    cards: { state: true }, cardEntity: { state: true }, cardBusy: { state: true },
    packagePreview: { state: true },
    sourceMode: { state: true }, sourceBusy: { state: true }, sourceSaving: { state: true },
    imageTick: { state: true },
  };

  declare private packagePreview?: PackagePreview;
  declare private sourceMode: SourceMode;
  declare private sourceBusy: boolean;
  declare private sourceSaving: boolean;

  static styles = panelStyles;

  declare hass?: HomeAssistant;
  declare narrow?: boolean;
  declare private scrolled: boolean;
  declare private show: Show;
  declare private page: Page;
  declare private deviceFilters: DeviceFilters;
  declare private supportedQuery: string;
  declare private catalogModelsOpen: boolean;
  declare private homeSegment: "devices" | "supported";
  declare private catalog?: Catalog;
  declare private devices: Device[];
  declare private supportedDevices: SupportedDevice[];
  declare private checkingUpdates: boolean;
  declare private device?: Device;
  declare private catalogDevice?: SupportedDevice;
  declare private catalogDetail?: CatalogDeviceDetail;
  declare private deviceMatches: Blueprint[];
  // A pending read is null. Only a validated response can confirm import state.
  declare private blueprintStatuses: Record<string, BlueprintLifecycleStatus | null | undefined>;
  declare private announcement?: Label;
  declare private menuOpen: boolean;
  declare private blueprintBusy: boolean;
  declare private quirk?: QuirkStatus;
  declare private quirkRestart: boolean;
  declare private quirkWorking: boolean;
  declare private quirkError?: Label;
  declare private detailLoading: boolean;
  declare private cards: DashboardCard[];
  declare private cardEntity: string | null;
  declare private cardBusy: boolean;
  declare private imageTick: number;
  private connection?: Connection;
  private sequence = 0;
  private selection = 0;
  private badgeObserver?: IntersectionObserver;
  private newDetail?: { selection: number; submitted: Set<NewExtension> };
  private listRequest = 0;
  private pendingSeen?: Promise<void>;
  // Session stack of Hub record ids. Remounts lose adjacency and fall back to replace.
  private recordStack: string[] = [];
  private routeSyncQueued = false;
  private applyingRoute = false;
  private backPending = false;
  private restoringRecord = false;
  private pendingScrollRestore: number | null = null;
  private scrollWrite = 0;
  private previewGeneration = 0;
  private historyApplied = false;

  /** Initialize reactive state through Lit accessors. */
  constructor() {
    super();
    this.scrolled = false;
    this.show = "loading";
    this.page = "list";
    this.deviceFilters = DEFAULT_DEVICE_FILTERS;
    this.supportedQuery = "";
    this.catalogModelsOpen = false;
    this.homeSegment = "devices";
    this.devices = [];
    this.supportedDevices = [];
    this.checkingUpdates = false;
    this.deviceMatches = [];
    this.blueprintStatuses = {};
    this.menuOpen = false;
    this.sourceMode = "bundled";
    this.sourceBusy = this.sourceSaving = false;
    this.blueprintBusy = false;
    this.quirkWorking = false;
    this.quirkRestart = false;
    this.detailLoading = false;
    this.cards = [];
    this.cardEntity = null;
    this.cardBusy = false;
    this.imageTick = 0;
  }

  /** True while the browser URL is already this panel, so a repeat event does not reload. */
  private hubRouteShown = false;

  /** Reload when the Hub route is shown again without recreating this element. */
  private readonly onLocation = () => {
    const shown = hubRouteShown();
    const returned = shown && !this.hubRouteShown;
    this.hubRouteShown = shown;
    if (!shown) this.stopNewBadges();
    if (!shown || !this.isConnected || !this.hass) return;
    if (returned) void this.load();
    else this.queueRouteSync();
  };

  /** Browser back and forward restore the Hub entry without a second load. */
  private readonly onPopState = () => {
    this.backPending = false;
    if (!hubRouteShown() || !this.isConnected || !this.hass) return;
    this.queueRouteSync();
  };

  /** Resume listening when HA reattaches the panel. */
  connectedCallback() {
    super.connectedCallback();
    this.hubRouteShown = hubRouteShown();
    window.addEventListener("location-changed", this.onLocation);
    window.addEventListener("popstate", this.onPopState);
    document.addEventListener("visibilitychange", this.observeNewBadges);
    this.syncConnection();
  }

  /** Remove HA listeners and invalidate outstanding work. */
  disconnectedCallback() {
    window.removeEventListener("location-changed", this.onLocation);
    window.removeEventListener("popstate", this.onPopState);
    document.removeEventListener("visibilitychange", this.observeNewBadges);
    window.clearTimeout(this.scrollWrite);
    super.disconnectedCallback();
    this.syncConnection();
  }

  private readonly deviceImageIds = new Map<string, string>();

  /** Follow the Hub's device matches, including multiple HA devices of one model. */
  protected willUpdate(changes: PropertyValues) {
    if (!changes.has("supportedDevices")) return;
    this.deviceImageIds.clear();
    const active = new Set<string>();
    for (const row of this.supportedDevices) {
      if (!row.image_id) continue;
      active.add(row.image_id);
      for (const id of row.matched_device_ids) this.deviceImageIds.set(id, row.image_id);
    }
    // A new panel starts with an empty list. Only a loaded catalog can retire artwork.
    if (this.show !== "ready") return;
    for (const [id, url] of this.productImages) {
      if (active.has(id)) continue;
      URL.revokeObjectURL(url);
      this.productImages.delete(id);
    }
    for (const id of this.pendingImages) if (!active.has(id)) this.pendingImages.delete(id);
    // Let failed images retry after each load.
    this.failedImages.clear();
  }

  /** Reuse loaded images across both lists and their detail pages. */
  protected updated(changes: PropertyValues) {
    if (changes.has("hass")) this.syncConnection();
    // Navigation and downloads also dismiss the fallback without an outside click.
    if (!nativeMenu && changes.has("menuOpen") && !this.menuOpen) {
      this.renderRoot.querySelector<HTMLElement>("#more-actions:popover-open")?.hidePopover();
    }
    // New pages start at the top. History restore waits until this render finishes.
    if (["page", "homeSegment"].some(key => changes.has(key) && changes.get(key) !== this[key as "page" | "homeSegment"])) {
      const content = this.renderRoot.querySelector(".content");
      if (this.pendingScrollRestore != null) {
        const top = this.pendingScrollRestore;
        this.pendingScrollRestore = null;
        queueMicrotask(() => content?.scrollTo(0, top));
      } else content?.scrollTo(0, 0);
    }
    if (!this.restoringRecord && (changes.has("deviceFilters") || changes.has("supportedQuery"))) {
      this.persistCurrentRecord();
    }
    // Child light-DOM hosts finish after this update. Wait before reading their markup.
    void this.syncRenderedChildren(changes);
  }

  /** Wait until internal page hosts have rendered, then load artwork and observe badges. */
  private async syncRenderedChildren(changes: PropertyValues) {
    await this.updateComplete;
    // Lit can replace a badge after an extension action without changing the detail.
    if (this.newDetail && ["show", "page", "detailLoading", "blueprintStatuses", "quirk", "cards", "menuOpen"]
      .some(key => changes.has(key))) this.observeNewBadges();
    if (!this.isConnected || this.show !== "ready" || !["list", "detail", "catalog"].includes(this.page)) {
      this.failedImages.clear();
      return;
    }
    // Skip unrelated HA state changes and individual image decode updates.
    if (!["show", "page", "homeSegment", "deviceFilters", "supportedQuery", "devices", "supportedDevices", "device", "catalogDevice"]
      .some(key => changes.has(key))) return;
    for (const art of this.renderRoot.querySelectorAll<HTMLElement>(".product-image[data-image]")) {
      const id = art.dataset.image;
      if (id && !this.productImages.has(id) && !this.pendingImages.has(id) && !this.failedImages.has(id)) {
        void this.loadProductImage(id);
      }
    }
  }

  /** Include child host updates so tests and image scans see the rendered page. */
  protected override async getUpdateComplete(): Promise<boolean> {
    const result = await super.getUpdateComplete();
    const children = [...this.renderRoot.querySelectorAll(
      "hub-app-bar, hub-device-list, hub-device-detail, hub-installed-cards, hub-catalog-source",
    )] as LitElement[];
    await Promise.all(children.map((child) => child.updateComplete));
    return result;
  }

  /** Decoded artwork shared by every panel of this HA connection. */
  private productImages = new Map<string, string>();
  // Request state stays local, so a removed panel cannot block a new one.
  private pendingImages = new Set<string>();
  private failedImages = new Set<string>();

  /** Attach to the artwork already loaded in this session. */
  private useSessionImages(connection: Connection) {
    const images = sessionImages.get(connection) ?? new Map<string, string>();
    if (images === this.productImages) return;
    sessionImages.set(connection, images);
    this.productImages = images;
    this.pendingImages = new Set();
    this.failedImages = new Set();
  }

  /** Keep the existing placeholder until an authenticated PNG has decoded. */
  private async loadProductImage(id: string) {
    const images = this.productImages;
    const pending = this.pendingImages;
    pending.add(id);
    let url: string | undefined;
    try {
      const response = await this.hass!.fetchWithAuth(`/api/sonoff_device_hub/images/${id}`);
      if (!response.ok) return;
      const blob = await response.blob();
      if (blob.type !== "image/png") return;
      url = URL.createObjectURL(blob);
      const image = new Image();
      image.src = url;
      await image.decode();
      // The catalog can retire an image while it loads.
      if (!pending.has(id)) return;
      // A removed panel can finish the same image first. Keep the URL already in use.
      if (!images.has(id)) images.set(id, url);
      this.imageTick += 1;
      this.requestUpdate();
    } catch {
      // Artwork failures must never change catalog or installation status.
    } finally {
      if (pending.delete(id) && !images.has(id) && images === this.productImages) this.failedImages.add(id);
      if (url && images.get(id) !== url) URL.revokeObjectURL(url);
    }
  }

  /** Resolve all panel labels from the current HA user language. */
  private get text() {
    return labelsFor(this.hass?.language || this.hass?.locale?.language);
  }

  /** Language passed to internal page components. */
  private get language() {
    return this.hass?.language || this.hass?.locale?.language;
  }

  /** Catalog models for the open Supported product, if a row or detail is loaded. */
  private catalogModels() {
    return this.catalogDetail?.model ?? this.catalogDevice?.model;
  }

  /** Attach to exactly one active HA connection. */
  private syncConnection() {
    const connection = this.isConnected ? this.hass?.connection : undefined;
    if (connection === this.connection) return;

    this.sequence += 1;
    this.selection += 1;
    this.stopNewBadges();
    this.pendingSeen = undefined;
    this.connection?.removeEventListener("ready", this.load);
    this.connection?.removeEventListener("disconnected", this.onDisconnect);
    this.connection = connection;
    connection?.addEventListener("ready", this.load);
    connection?.addEventListener("disconnected", this.onDisconnect);
    if (connection) {
      this.useSessionImages(connection);
      void this.load();
    }
  }

  /** Drop old responses and announce a connection loss without stale status. */
  private onDisconnect = () => {
    this.sequence += 1;
    this.selection += 1;
    this.stopNewBadges();
    this.pendingSeen = undefined;
    this.historyApplied = false;
    // The menu disappears with the connection. Do not bring it back open.
    this.menuOpen = false;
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
    this.stopNewBadges();
    if (this.show !== "ready") this.show = "loading";
    try {
      // Keep loading while the config entry is still starting.
      if (this.pendingSeen) await this.pendingSeen;
      if (sequence !== this.sequence) return;
      let overview: Awaited<ReturnType<typeof getOverview>> | undefined;
      for (let attempt = 0; attempt < ENTRY_WAIT_LIMIT; attempt += 1) {
        try {
          overview = await getOverview(hass);
          break;
        } catch (error) {
          if (!entryStillStarting(error) || attempt + 1 === ENTRY_WAIT_LIMIT) throw error;
          await new Promise((resolve) => setTimeout(resolve, ENTRY_WAIT_MS));
          if (sequence !== this.sequence || !this.connection?.connected) return;
        }
      }
      if (!overview || sequence !== this.sequence) return;
      this.catalog = overview.catalog;
      this.devices = overview.devices;
      this.supportedDevices = overview.supported;
      // Render immediately with the last comparison and refresh badges in the background.
      void this.refreshList(overview.revision);
      // Reloading the same detail keeps the Quirk restart reminder until the user leaves.
      const keepRestart = this.quirkRestart &&
        (this.page === "detail" || this.page === "catalog");
      if (!this.quirkWorking) {
        this.quirkRestart = false;
        this.quirkError = undefined;
      }
      this.detailLoading = false;
      this.show = "ready";
      await this.applyLocation({ keepRestart, fromLoad: true });
    } catch {
      if (sequence === this.sequence) this.show = "error";
    }
  };

  /** True when this document is the Hub route and can store page URLs. */
  private hubHistoryAvailable() {
    return hubRouteShown();
  }

  /** Current rendered page as a Hub URL target. */
  private currentHubPage(): HubPage {
    if (this.page === "detail" && this.device) return { page: "device", id: this.device.id };
    if (this.page === "catalog" && this.catalogDevice) return { page: "model", id: this.catalogDevice.id };
    if (this.page === "source") return { page: "source" };
    if (this.page === "cards") return { page: "cards" };
    if (this.page === "list" && this.homeSegment === "supported") return { page: "supported" };
    return { page: "home" };
  }

  /** Coalesce popstate and location-changed from the same browser navigation. */
  private queueRouteSync() {
    if (this.applyingRoute) {
      this.routeSyncQueued = true;
      return;
    }
    if (this.routeSyncQueued) return;
    this.routeSyncQueued = true;
    queueMicrotask(() => {
      this.routeSyncQueued = false;
      if (this.show === "ready") void this.applyLocation({ fromHistory: true });
    });
  }

  /** Save filters and scroll onto the current history entry. */
  private persistCurrentRecord() {
    if (!this.hubHistoryAvailable() || this.restoringRecord || !this.historyApplied) return;
    const current = readHubRecord() ?? { id: newHubRecordId() };
    writeHubHistory("replace", location.pathname + location.search + location.hash, {
      ...current,
      deviceFilters: this.deviceFilters,
      supportedQuery: this.supportedQuery,
      scrollTop: this.renderRoot.querySelector(".content")?.scrollTop ?? current.scrollTop ?? 0,
    });
  }

  /** Ensure the visible entry has a Hub record id without inventing a parent page. */
  private ensureHubRecord() {
    if (!this.hubHistoryAvailable()) return;
    const current = readHubRecord();
    if (current) {
      // Keep the visit stack. Forward travel can land on an id that is not in it yet.
      if (!this.recordStack.length) this.recordStack = [current.id];
      return current;
    }
    const record: HubRecord = {
      id: newHubRecordId(),
      deviceFilters: this.deviceFilters,
      supportedQuery: this.supportedQuery,
      scrollTop: 0,
    };
    writeHubHistory("replace", location.pathname + location.search + location.hash, record);
    this.recordStack = [record.id];
    return record;
  }

  /** Replace the current entry with a valid Hub page and drop a stale source. */
  private replaceHubPage(page: HubPage) {
    if (!this.hubHistoryAvailable()) return;
    const current = readHubRecord();
    const record: HubRecord = {
      id: current?.id ?? newHubRecordId(),
      deviceFilters: this.deviceFilters,
      supportedQuery: this.supportedQuery,
      scrollTop: 0,
    };
    writeHubHistory("replace", hubHref(page), record);
    this.recordStack = [record.id];
  }

  /** Open a different Hub page and remember the page that started the visit. */
  private async navigateTo(target: HubPage, device?: Device, model?: SupportedDevice) {
    if (this.backPending || this.show !== "ready") return;
    if (sameHubPage(this.currentHubPage(), target)) return;
    this.menuOpen = false;
    if (this.hubHistoryAvailable()) {
      this.persistCurrentRecord();
      const source = this.ensureHubRecord();
      const record: HubRecord = {
        id: newHubRecordId(),
        sourceId: source?.id,
        sourceHref: location.pathname + location.search,
        deviceFilters: this.deviceFilters,
        supportedQuery: this.supportedQuery,
        scrollTop: 0,
      };
      writeHubHistory("push", hubHref(target), record);
      this.recordStack.push(record.id);
    }
    await this.showHubPage(target, false, device, model);
  }

  /** Apply the current URL after load, remount or history travel. */
  private async applyLocation(options: { keepRestart?: boolean; fromLoad?: boolean; fromHistory?: boolean } = {}) {
    if (this.applyingRoute) return;
    this.applyingRoute = true;
    try {
      if (!this.hubHistoryAvailable()) {
        if (options.fromLoad) await this.showHubPage(this.currentHubPage(), options.keepRestart);
        this.historyApplied = true;
        return;
      }
      const parsed = parseHubSearch(location.search);
      if (parsed === "invalid") {
        this.replaceHubPage({ page: "home" });
        await this.showHubPage({ page: "home" });
        this.historyApplied = true;
        return;
      }
      if (parsed.page === "source" && this.catalog?.developer !== true) {
        this.replaceHubPage({ page: "home" });
        await this.showHubPage({ page: "home" });
        this.historyApplied = true;
        return;
      }
      const record = this.ensureHubRecord();
      if (record) {
        if (options.fromHistory) {
          const index = this.recordStack.lastIndexOf(record.id);
          // Back trims the stack. Forward appends the restored entry again.
          this.recordStack = index >= 0 ? this.recordStack.slice(0, index + 1) : [...this.recordStack, record.id];
        }
        this.restoreRecordState(record, Boolean(options.fromHistory));
      }
      if (parsed.page === "device") {
        const device = this.devices.find((item) => item.id === parsed.id);
        if (!device) {
          this.replaceHubPage({ page: "home" });
          await this.showHubPage({ page: "home" });
          this.announcement = "deviceUnavailable";
          this.historyApplied = true;
          return;
        }
        await this.showHubPage(parsed, options.keepRestart, device);
        this.historyApplied = true;
        return;
      }
      if (parsed.page === "model") {
        const model = this.supportedDevices.find((item) => item.id === parsed.id);
        if (!model) {
          this.replaceHubPage({ page: "supported" });
          await this.showHubPage({ page: "supported" });
          this.announcement = "modelUnavailable";
          this.historyApplied = true;
          return;
        }
        await this.showHubPage(parsed, options.keepRestart, undefined, model);
        this.historyApplied = true;
        return;
      }
      await this.showHubPage(parsed, options.keepRestart);
      this.historyApplied = true;
    } finally {
      this.applyingRoute = false;
      if (this.routeSyncQueued) {
        this.routeSyncQueued = false;
        this.queueRouteSync();
      }
    }
  }

  /** Restore list filters and the saved scroll position for this history entry. */
  private restoreRecordState(record: HubRecord, restoreScroll = false) {
    this.restoringRecord = true;
    if (record.deviceFilters) this.deviceFilters = record.deviceFilters;
    if (typeof record.supportedQuery === "string") this.supportedQuery = record.supportedQuery;
    if (restoreScroll) this.pendingScrollRestore = record.scrollTop ?? 0;
    this.restoringRecord = false;
  }

  /** Render one Hub page and load the data that page needs. */
  private async showHubPage(
    target: HubPage, keepRestart = false, device?: Device, model?: SupportedDevice,
  ) {
    // Arrow, browser history and direct URL changes all leave Catalog source here.
    if (this.page === "source" && target.page !== "source") this.discardPreview();
    this.announcement = this.announcement === "deviceUnavailable" || this.announcement === "modelUnavailable"
      ? this.announcement : undefined;
    if (target.page === "home" || target.page === "supported") {
      const nextSegment = target.page === "supported" ? "supported" : "devices";
      const revisitList = this.page !== "list";
      this.homeSegment = nextSegment;
      this.page = "list";
      this.device = undefined;
      this.catalogDevice = undefined;
      this.catalogDetail = undefined;
      // Returning to a list still compares installed versions. The first paint does not.
      if (revisitList && this.devices.length) await this.backToList();
      return;
    }
    if (target.page === "device") {
      const row = device ?? this.devices.find((item) => item.id === target.id);
      if (row) await this.openDevice(row, keepRestart);
      return;
    }
    if (target.page === "model") {
      const row = model ?? this.supportedDevices.find((item) => item.id === target.id);
      if (row) await this.openCatalogDevice(row, keepRestart);
      return;
    }
    if (target.page === "cards") {
      await this.showInstalledCards();
      return;
    }
    await this.loadCatalogSource();
  }

  /** Choose the arrow target from hierarchy or the recorded opener. */
  private backParent(): HubPage {
    const current = this.currentHubPage();
    if (current.page === "source" || current.page === "cards") return this.sourcePage(readHubRecord());
    return parentHubPage(current);
  }

  /** Merge scroll writes and ignore a timer that belongs to a previous record. */
  private queueScrollWrite() {
    if (!this.hubHistoryAvailable() || this.restoringRecord) return;
    const id = readHubRecord()?.id;
    window.clearTimeout(this.scrollWrite);
    this.scrollWrite = window.setTimeout(() => {
      if (readHubRecord()?.id !== id) return;
      this.persistCurrentRecord();
    }, 120);
  }

  /** Return by history when the previous entry is the known parent, otherwise replace. */
  private goBack = () => {
    if (this.backPending || this.sourceBusy) return;
    const current = this.currentHubPage();
    const record = readHubRecord();
    const parent = current.page === "source" || current.page === "cards"
      ? this.sourcePage(record) : parentHubPage(current);
    const previousId = this.recordStack.length > 1 ? this.recordStack[this.recordStack.length - 2] : undefined;
    if (this.hubHistoryAvailable() && record?.sourceId && previousId === record.sourceId) {
      this.persistCurrentRecord();
      this.backPending = true;
      history.back();
      return;
    }
    this.replaceHubPage(parent);
    void this.showHubPage(parent);
  };

  /** Global pages return to the recorded opener, or home when that source is missing. */
  private sourcePage(record?: HubRecord): HubPage {
    if (!record?.sourceHref) return { page: "home" };
    try {
      const url = new URL(record.sourceHref, location.origin);
      const parsed = parseHubSearch(url.search);
      return parsed === "invalid" ? { page: "home" } : parsed;
    } catch {
      return { page: "home" };
    }
  }

  /** Fetch developer source settings. A late reply must not reopen this page. */
  private async loadCatalogSource() {
    if (!this.hass) return;
    const selection = ++this.selection;
    try {
      const source = await this.hass.callWS<{
        mode: SourceMode; developer?: boolean;
      }>({
        type: "sonoff_device_hub/get_catalog_source",
      });
      if (selection !== this.selection) return;
      if (!source.developer) {
        this.replaceHubPage({ page: "home" });
        await this.showHubPage({ page: "home" });
        return;
      }
      this.sourceMode = source.mode === "package" ? "package" : "bundled";
      this.announcement = undefined;
      this.homeSegment = "devices";
      this.page = "source";
    } catch {
      if (selection === this.selection) this.announcement = "sourceSaveError";
    }
  }

  /** Load the authenticated source settings as a dedicated panel page. */
  private openCatalogSource = async () => {
    this.menuOpen = false;
    if (!this.hass || this.sourceBusy) return;
    await this.navigateTo({ page: "source" });
  };

  /** Upload to the authenticated preview endpoint before showing the confirmation. */
  private async previewZip(event: Event) {
    const input = event.target as HTMLInputElement;
    const file = input.files?.[0];
    if (!file || !this.hass || this.sourceBusy) return;
    this.discardPreview();
    const generation = this.previewGeneration;
    this.sourceBusy = true;
    this.announcement = undefined;
    try {
      // The filename is never used to determine package identity.
      const response = await this.hass.fetchWithAuth("/api/sonoff_device_hub/package", {
        method: "POST", body: file, headers: { "Content-Type": "application/zip" },
      });
      if (!response.ok) throw new Error("upload");
      const preview = await response.json() as PackagePreview;
      // A late upload may only cancel its own candidate after the user has left.
      if (generation !== this.previewGeneration || this.page !== "source") {
        void this.hass.callWS({ type: "sonoff_device_hub/cancel_package", token: preview.token }).catch(() => {});
        return;
      }
      this.packagePreview = preview;
    } catch {
      if (generation === this.previewGeneration && this.page === "source") this.announcement = "packageInvalid";
    } finally {
      input.value = "";
      if (generation === this.previewGeneration) this.sourceBusy = false;
    }
  }

  /** Drop the administrator's uncommitted candidate when leaving the form. */
  private discardPreview() {
    if (this.sourceSaving) return;
    this.previewGeneration += 1;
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
      });
      this.announcement = undefined;
      await this.load();
      this.packagePreview = undefined;
    } catch (error) {
      if (this.page === "source") {
        this.announcement = errorCode(error) === "fake_ip_blocked" ? "sourceFakeIpBlocked"
          : errorCode(error) === "package_static" ? "packageStatic"
          : errorCode(error) === "package_expired" ? "packageExpired"
          : errorCode(error) === "use_zip" ? "packageUseZip" : "sourceSaveError";
      }
    } finally {
      this.sourceSaving = false;
      this.sourceBusy = false;
    }
  };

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

  /** Return to the searchable list without clearing the current filter. */
  private async backToList() {
    ++this.selection;
    this.page = "list";
    this.device = undefined;
    this.catalogDevice = undefined;
    this.catalogDetail = undefined;
    this.deviceMatches = [];
    this.blueprintStatuses = {};
    this.quirk = undefined;
    if (!this.quirkWorking) {
      this.quirkRestart = false;
      this.quirkError = undefined;
    }
    this.detailLoading = false;
    this.announcement = undefined;
    await this.refreshList();
  }

  /** Keep the first list usable while HA checks for edits outside Hub. */
  private async refreshList(revision?: number) {
    const hass = this.hass;
    if (!hass || !this.connection?.connected) return;
    const sequence = this.sequence;
    const request = ++this.listRequest;
    this.checkingUpdates = true;
    try {
      const [comparison] = await Promise.all([call(hass, "compare_extension_updates", isCompared), this.pendingSeen]);
      // Returning from detail also refreshes inventory and per-user NEW badges.
      if (sequence !== this.sequence || request !== this.listRequest || comparison.update_revision === revision) return;
      const overview = await getOverview(hass);
      if (sequence !== this.sequence || request !== this.listRequest) return;
      this.devices = overview.devices;
      this.supportedDevices = overview.supported;
      this.catalog = overview.catalog;
    } catch {
      if (sequence === this.sequence && request === this.listRequest && this.page === "list") this.announcement = "error";
    } finally {
      if (request === this.listRequest) this.checkingUpdates = false;
    }
  }

  /** Open a managed device and load only its applicable blueprints and quirk. */
  private async openDevice(device: Device, keepRestart = false) {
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
    this.quirk = undefined;
    this.quirkRestart = keepRestart;
    if (!this.quirkWorking) this.quirkError = undefined;
    this.detailLoading = true;
    this.announcement = undefined;
    let incomplete = false;
    try {
      // Only Blueprint lifecycle reads depend on the device match response.
      const [, , quirks] = await Promise.all([
        list(this.hass, "list_extensions", isBlueprint, { device_id: device.id }).then(async matches => {
          if (selection !== this.selection) return;
          this.deviceMatches = matches;
          await this.loadBlueprintStatuses(matches);
        }),
        this.loadDashboardCards(selection).catch(() => { incomplete = true; }),
        device.integration === "zha"
          ? call(this.hass, "get_quirk", isQuirkStatus, { device_id: device.id })
            .catch(() => { incomplete = true; return { quirk: null }; })
          : undefined,
      ]);
      if (selection !== this.selection) return;
      this.quirk = quirks?.quirk ?? undefined;
      if (incomplete) this.announcement = "detailIncomplete";
      if (device.new_extensions?.length) this.newDetail = { selection, submitted: new Set() };
    } catch (error) {
      if (selection === this.selection) {
        this.announcement = "error";
        if (errorCode(error) === "not_found") await this.load();
      }
      return;
    } finally {
      if (selection === this.selection) this.detailLoading = false;
    }
  }

  /** Drop callbacks and deduplication state when the current detail becomes invalid. */
  private stopNewBadges() {
    this.badgeObserver?.disconnect();
    this.badgeObserver = undefined;
    this.newDetail = undefined;
  }

  /** Observe the badges themselves, including clipping by the HA panel's scroll container. */
  private readonly observeNewBadges = () => {
    const { newDetail, device, hass } = this;
    if (!newDetail || newDetail.selection !== this.selection || !device?.discovery_token ||
        !hass?.connection.connected || !this.isConnected || !this.hubRouteShown ||
        this.page !== "detail" || this.show !== "ready") {
      this.stopNewBadges();
      return;
    }
    this.badgeObserver?.disconnect();
    this.badgeObserver = undefined;
    if (document.hidden || this.menuOpen || this.detailLoading) return;

    const badges = new Map<Element, NewExtension>();
    for (const badge of this.renderRoot.querySelectorAll<HTMLElement>(".detail-groups .new-badge")) {
      const { type, id } = badge.dataset;
      const item = device.new_extensions?.find(ext => ext.type === type && ext.id === id);
      if (item && !newDetail.submitted.has(item)) badges.set(badge, item);
    }
    if (!badges.size) return;

    const observer = new IntersectionObserver(entries => {
      if (observer !== this.badgeObserver || newDetail.selection !== this.selection || !this.hubRouteShown ||
          this.page !== "detail" || document.hidden || this.menuOpen || !hass.connection.connected) return;
      const extensions: NewExtension[] = [];
      for (const { target, isIntersecting, intersectionRatio, intersectionRect } of entries) {
        if (!target.isConnected || !isIntersecting || intersectionRatio < 0.5 ||
            !intersectionRect.width || !intersectionRect.height) continue;
        const item = badges.get(target);
        if (!item || newDetail.submitted.has(item)) continue;
        newDetail.submitted.add(item);
        extensions.push(item);
      }
      if (!extensions.length) return;

      // Wait for all batches in parallel on return, bounded even if a reply is lost.
      const batch = new Promise<void>(resolve => {
        const timeout = window.setTimeout(resolve, 3000);
        void hass.callWS({
          type: "sonoff_device_hub/mark_extensions_seen",
          device_id: device.id, discovery_token: device.discovery_token, extensions,
        }).then(reply => {
          if (this.newDetail !== newDetail) return;
          // A rejected snapshot must not acknowledge any further badges.
          if (!isSeen(reply)) return this.stopNewBadges();
          for (const [badge, item] of badges) {
            if (extensions.includes(item)) observer.unobserve(badge);
          }
        }).catch(() => {
          // Leave the list unchanged. A later visibility crossing can retry.
          for (const item of extensions) newDetail.submitted.delete(item);
        }).finally(() => {
          window.clearTimeout(timeout);
          resolve();
        });
      });
      this.pendingSeen = Promise.all([this.pendingSeen, batch]).then(() => undefined);
    }, { threshold: 0.5 });
    this.badgeObserver = observer;
    for (const badge of badges.keys()) observer.observe(badge);
  };

  /** Open a Supported catalog model and load model-scoped blueprints, quirks, and cards. */
  private async openCatalogDevice(row: SupportedDevice, keepRestart = false) {
    if (!this.hass) return;
    const selection = ++this.selection;
    this.page = "catalog";
    this.catalogDevice = row;
    this.catalogDetail = undefined;
    this.catalogModelsOpen = false;
    this.device = undefined;
    this.cards = [];
    this.cardEntity = null;
    this.deviceMatches = [];
    this.blueprintStatuses = {};
    this.quirk = undefined;
    this.quirkRestart = keepRestart;
    if (!this.quirkWorking) this.quirkError = undefined;
    this.detailLoading = true;
    this.announcement = undefined;
    let incomplete = false;
    try {
      const detail = await call(this.hass, "get_catalog_device", isCatalogDeviceDetail, {
        catalog_device_id: row.id,
      });
      if (selection !== this.selection) return;
      this.catalogDetail = detail;
      this.deviceMatches = detail.blueprints.map((item) => ({
        id: item.id,
        name: item.name,
        models: detail.model,
        publisher: "",
        repository: "",
        test_only: item.test_only,
        selection: { version: null, state: "available" as const },
      }));
      // All three extension types can now resolve independently.
      const [, , quirks] = await Promise.all([
        this.loadBlueprintStatuses(this.deviceMatches),
        this.loadDashboardCards(selection).catch(() => { incomplete = true; }),
        detail.quirks.length
          ? call(this.hass, "get_quirk", isQuirkStatus, { extension_id: detail.quirks[0].id })
            .catch(() => { incomplete = true; return { quirk: null }; })
          : undefined,
      ]);
      if (selection !== this.selection) return;
      this.quirk = quirks?.quirk ?? undefined;
      if (incomplete) this.announcement = "detailIncomplete";
    } catch (error) {
      if (selection === this.selection) {
        this.announcement = "error";
        if (errorCode(error) === "not_found") {
          // A stale list must not reopen a retired model on the next load.
          this.catalogDevice = undefined;
          this.replaceHubPage({ page: "supported" });
          await this.showHubPage({ page: "supported" });
          this.announcement = "modelUnavailable";
        }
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
    this.homeSegment = "devices";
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
    // Confirm the packaged module version displayed for this card.
    const canInstall = !remove && (card.state === "available" || canUpdateCard(card))
      && card.installable !== false && !this.catalog?.local_preview;
    if (!remove && !canInstall) return;
    if (!remove && !deviceId && !catalogDeviceId) return;
    const tag = card.candidate_tag ?? "";
    const confirmText = remove ? formatLabel(this.text.cardRemoveConfirm, { title: card.title })
      : formatLabel(card.state === "installed" ? this.text.cardUpdateConfirm : this.text.cardInstallConfirm,
        { title: card.title, tag });
    if (!window.confirm(confirmText)) return;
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

  /** Confirm install, update, and removal in the same browser dialog. */
  private async changeQuirk(action: QuirkAction) {
    if (!this.hass || !this.quirk || this.quirkWorking) return;
    if (action !== "remove" && !this.quirk.zha_configured) return;
    if (action === "update" && !this.quirk.update_available) return;
    if (this.page !== "catalog" && !this.device) return;
    const stagedVersion = action === "install" || action === "update" ? this.quirk.available_version : null;
    const versionLabel = stagedVersion ? ` ${stagedVersion}` : "";
    // Catalog confirms use the same short model label as the product title.
    const model = this.page === "catalog" ? catalogLabel(this.catalogModels(), this.supportedQuery) ?? this.quirk.device_model : this.quirk.device_model;
    if (action === "install" && !window.confirm(formatLabel(this.text.quirkInstallConfirm, {
      model, version: versionLabel,
    }))) return;
    if (action === "update" && !window.confirm(formatLabel(this.text.quirkUpdateConfirm, {
      model, version: versionLabel,
    }))) return;
    if (action === "remove" && !window.confirm(formatLabel(this.text.quirkRemoveConfirm, {
      model,
    }))) return;
    const selection = this.selection;
    const scope = this.page === "catalog"
      ? { extension_id: this.quirk.extension_id }
      : { device_id: this.device!.id };
    this.quirkWorking = true;
    this.quirkError = undefined;
    try {
      const plan = await call(this.hass, "prepare_quirk", isQuirkPlan, { action, ...scope });
      if (selection !== this.selection) return;
      if (plan.action !== action || (stagedVersion && plan.version !== stagedVersion)) throw new Error("format");
      // Display the exact backup from preflight before allowing any file change.
      if (action !== "remove" && plan.backup) {
        if (!window.confirm(formatLabel(this.text.quirkBackupConfirm, {
          source: plan.backup.source, destination: plan.backup.destination,
        }))) return;
      }
      const response = await call(this.hass, "approve_quirk", isQuirkApproval, {
        plan_id: plan.plan_id, ...scope,
      });
      if (selection !== this.selection) return;
      this.quirk = response.quirk ?? undefined;
      // A no-op cannot undo a previous change in this detail.
      this.quirkRestart ||= response.restart_required;
    } catch (error) {
      if (selection === this.selection) {
        const code = errorCode(error);
        if (code === "zha_not_configured" && this.quirk) {
          // ZHA was removed while this detail was open.
          this.quirk = { ...this.quirk, zha_configured: false };
          return;
        }
        this.quirkError = code === "custom_quirk_conflict" || code === "built_in_quirk_conflict" ? "quirkConflict" :
          code === "quirks_restart_required" ? "quirkRestartRequired" :
          code === "quirks_config_unavailable" ? "quirkConfigUnavailable" :
          "quirkFailed";
      }
    } finally {
      this.quirkWorking = false;
    }
  }

  /** Load the requested rows for either detail page, a retry or a confirmed deletion. */
  private async loadBlueprintStatuses(items: Blueprint[]) {
    const hass = this.hass;
    const selection = this.selection;
    const rows = items.filter(item => !item.test_only && this.blueprintStatuses[item.id] !== null);
    if (!hass || !rows.length) return;

    const statuses: typeof this.blueprintStatuses = {};
    for (const { id } of rows) statuses[id] = null;
    this.blueprintStatuses = { ...this.blueprintStatuses, ...statuses };
    await Promise.all(rows.map(async ({ id }) => {
      statuses[id] = await call(hass, "get_blueprint_lifecycle", isBlueprintLifecycle, {
        extension_id: id,
      }).catch(() => undefined);
    }));
    // Independent retries can finish in any order or after navigation.
    if (selection === this.selection) this.blueprintStatuses = { ...this.blueprintStatuses, ...statuses };
  }

  /** Hand off to HA's official import dialog (Import or Override / re-import) with catalog URL prefilled. */
  private async openOfficialImport(extensionId: string) {
    const url = this.blueprintStatuses[extensionId]?.source_url;
    if (!url || this.blueprintBusy) return;
    const selection = this.selection;
    this.announcement = undefined;
    try {
      const digest = this.catalog?.active_digest
        ?? (this.catalog?.source_mode === "package" ? this.catalog.package_digest : null);
      if (digest) {
        this.blueprintBusy = true;
        const result = await this.hass?.callWS<{url: string}>({
          type: "sonoff_device_hub/package_blueprint", extension_id: extensionId, digest,
        });
        if (selection !== this.selection) return;
        if (result?.url !== url) throw new Error("source changed");
      }
      this.persistCurrentRecord();
      openHaBlueprintImport(url);
    } catch {
      if (selection === this.selection) {
        this.announcement = (this.catalog?.active_digest || this.catalog?.source_mode === "package")
          ? "packageStatic" : "blueprintImportFailed";
      }
    } finally {
      this.blueprintBusy = false;
    }
  }

  /** Confirm deletion and refresh the target's local Blueprint status. */
  private async deleteBlueprint(item: Blueprint) {
    const hass = this.hass;
    if (!hass || this.blueprintBusy || !window.confirm(formatLabel(this.text.blueprintRemoveConfirm, { name: item.name }))) return;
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
      // The deletion succeeded. A failed readback can only retry the status check.
      await this.loadBlueprintStatuses([item]);
    } catch (error) {
      if (selection === this.selection) {
        this.announcement = errorCode(error) === "blueprint_in_use" ? "blueprintInUse" : "blueprintFailed";
      }
    } finally {
      this.blueprintBusy = false;
    }
  }

  /** Match HA's own menu button: only when the sidebar is hidden and HA may open it. */
  private get showSidebarToggle() {
    const hass = this.hass;
    return !!hass && !hass.kioskMode && !hass.auth?.external?.config?.hasSidebar &&
      (!!this.narrow || hass.dockedSidebar === "always_hidden");
  }

  /** Ask the HA shell to open its sidebar. HA does not add this button to custom panels. */
  private readonly toggleSidebar = () => {
    this.dispatchEvent(new CustomEvent("hass-toggle-menu", { bubbles: true, composed: true }));
  };

  /** Open a list or detail page requested by a child component. */
  private readonly onNavigate = (event: CustomEvent<{
    page: "supported" | "device" | "model"; id?: string; device?: Device; model?: SupportedDevice;
  }>) => {
    const detail = event.detail;
    if (detail.page === "supported") void this.navigateTo({ page: "supported" });
    else if (detail.page === "device" && detail.id) void this.navigateTo({ page: "device", id: detail.id }, detail.device);
    else if (detail.page === "model" && detail.id) void this.navigateTo({ page: "model", id: detail.id }, undefined, detail.model);
  };

  /** Run a more-actions item chosen in the app bar. */
  private readonly onMenu = (event: CustomEvent<string>) => {
    if (event.detail === "source") void this.openCatalogSource();
    else if (event.detail === "download") void this.download();
    else if (event.detail === "cards") void this.navigateTo({ page: "cards" });
  };

  /** Keep badge observation in sync with the more-actions menu. */
  private readonly onMenuOpen = (event: CustomEvent<boolean>) => {
    this.menuOpen = event.detail;
  };

  /** Apply list filters emitted by the device list. */
  private readonly onFilters = (event: CustomEvent<DeviceFilters>) => {
    this.deviceFilters = event.detail;
  };

  /** Apply the Supported search emitted by the model list. */
  private readonly onSupportedQuery = (event: CustomEvent<string>) => {
    this.supportedQuery = event.detail;
  };

  /** Save the current Hub entry, then follow an in-app HA link. */
  private readonly onFollowLink = (event: CustomEvent<string>) => {
    this.persistCurrentRecord();
    openHaPath(event.detail);
  };

  /** Switch catalog source tabs and drop an uncommitted ZIP preview. */
  private readonly onSourceMode = (event: CustomEvent<SourceMode>) => {
    const mode = event.detail;
    if (this.sourceBusy || mode === this.sourceMode) return;
    this.discardPreview();
    this.sourceMode = mode;
    this.announcement = undefined;
  };

  /** Render product views in the single Hub route. */
  render() {
    const t = this.text;
    const catalog = this.catalog;
    // Only the home view uses the HA sidebar button. Other views return to their parent list.
    const home = this.page === "list" && this.homeSegment === "devices";
    const back = this.show === "ready" && !home;
    const parent = this.backParent();
    const title = !back ? t.title :
      this.page === "detail" ? this.device?.name :
      this.page === "catalog" ? catalogLabel(this.catalogModels(), this.supportedQuery) :
      this.page === "source" ? t.catalogSource :
      this.page === "cards" ? t.installedCards : t.supportedDevices;
    const backLabel = parent.page === "supported" ? t.backToSupported :
      parent.page === "home" ? t.backToDevices : t.backToPrevious;
    const heading = title ?? t.title;
    const issue = this.show === "error" ? "error" : this.show === "ready" ? this.announcement : undefined;
    const warning = issue === "detailIncomplete" || issue === "deviceUnavailable" ||
      issue === "modelUnavailable" || issue === "blueprintInUse";
    const headingTitle = this.page === "catalog" ? this.catalogModels()?.join(" / ") ?? heading : heading;
    return html`
      <hub-app-bar
        .language=${this.language}
        .scrolled=${this.scrolled}
        .show=${this.show}
        .heading=${heading}
        .headingTitle=${headingTitle}
        .back=${back}
        .backLabel=${backLabel}
        .backDisabled=${this.sourceBusy || this.backPending}
        .showSidebarToggle=${this.showSidebarToggle}
        .menuOpen=${this.menuOpen}
        .catalog=${this.catalog}
        @hub-back=${this.goBack}
        @hub-toggle-sidebar=${this.toggleSidebar}
        @hub-menu=${this.onMenu}
        @hub-menu-open=${this.onMenuOpen}
      ></hub-app-bar>
      <div class="content" @scroll=${(event: Event) => {
        this.scrolled = (event.currentTarget as HTMLElement).scrollTop > 0;
        this.queueScrollWrite();
      }}><main>
        <div class="notice" role=${issue && customElements.get("ha-alert") ? nothing : "status"}>
          ${issue ? html`<ha-alert alert-type=${warning ? "warning" : "error"}>${t[issue]}</ha-alert>`
            : this.show !== "ready" ? t[this.show] : this.checkingUpdates && this.page === "list" && this.homeSegment === "supported" ? t.updates + "…" : ""}
        </div>
        ${this.show === "error" ? staticHtml`<${action} appearance="outlined" @click=${this.load}><span>${t.retry}</span></${action}>` : null}
        ${this.show === "ready" && catalog ? html`
          ${this.page === "source" ? html`
            <hub-catalog-source
              .language=${this.language}
              .catalog=${this.catalog}
              .sourceMode=${this.sourceMode}
              .sourceBusy=${this.sourceBusy}
              .sourceSaving=${this.sourceSaving}
              .packagePreview=${this.packagePreview}
              @hub-source-mode=${this.onSourceMode}
              @hub-preview-zip=${(event: CustomEvent<Event>) => void this.previewZip(event.detail)}
              @hub-save-source=${(event: CustomEvent<SubmitEvent>) => void this.saveCatalogSource(event.detail)}
            ></hub-catalog-source>` : this.page === "cards" ? html`
            <hub-installed-cards
              .language=${this.language}
              .cards=${this.cards}
              .catalog=${this.catalog}
              .cardBusy=${this.cardBusy}
              @hub-change-card=${(event: CustomEvent<{ card: DashboardCard; remove: boolean }>) =>
                void this.changeDashboardCard(event.detail.card, event.detail.remove)}
              @hub-reload-cards=${() => void this.loadDashboardCards()}
            ></hub-installed-cards>` : this.page === "detail" || this.page === "catalog" ? html`
            <hub-device-detail
              .language=${this.language}
              .page=${this.page}
              .hassDevices=${this.hass?.devices}
              .device=${this.device}
              .catalogDevice=${this.catalogDevice}
              .catalogDetail=${this.catalogDetail}
              .catalog=${this.catalog}
              .catalogModelsOpen=${this.catalogModelsOpen}
              .supportedQuery=${this.supportedQuery}
              .deviceMatches=${this.deviceMatches}
              .blueprintStatuses=${this.blueprintStatuses}
              .blueprintBusy=${this.blueprintBusy}
              .quirk=${this.quirk}
              .quirkRestart=${this.quirkRestart}
              .quirkWorking=${this.quirkWorking}
              .quirkError=${this.quirkError}
              .detailLoading=${this.detailLoading}
              .cards=${this.cards}
              .cardBusy=${this.cardBusy}
              .productImages=${this.productImages}
              .deviceImageIds=${this.deviceImageIds}
              .imageTick=${this.imageTick}
              .announcement=${this.announcement}
              @hub-toggle-models=${() => { this.catalogModelsOpen = !this.catalogModelsOpen; }}
              @hub-follow-link=${this.onFollowLink}
              @hub-open-source=${this.openCatalogSource}
              @hub-retry-blueprint=${(event: CustomEvent<Blueprint>) => void this.loadBlueprintStatuses([event.detail])}
              @hub-import-blueprint=${(event: CustomEvent<string>) => void this.openOfficialImport(event.detail)}
              @hub-delete-blueprint=${(event: CustomEvent<Blueprint>) => void this.deleteBlueprint(event.detail)}
              @hub-change-quirk=${(event: CustomEvent<QuirkAction>) => void this.changeQuirk(event.detail)}
              @hub-change-card=${(event: CustomEvent<{ card: DashboardCard; remove: boolean }>) =>
                void this.changeDashboardCard(event.detail.card, event.detail.remove)}
              @hub-reload-cards=${() => void this.loadDashboardCards()}
            ></hub-device-detail>`
            : html`
            <hub-device-list
              .language=${this.language}
              .homeSegment=${this.homeSegment}
              .devices=${this.devices}
              .supportedDevices=${this.supportedDevices}
              .deviceFilters=${this.deviceFilters}
              .supportedQuery=${this.supportedQuery}
              .checkingUpdates=${this.checkingUpdates}
              .productImages=${this.productImages}
              .deviceImageIds=${this.deviceImageIds}
              .imageTick=${this.imageTick}
              @hub-navigate=${this.onNavigate}
              @hub-filters=${this.onFilters}
              @hub-supported-query=${this.onSupportedQuery}
            ></hub-device-list>`}
        ` : null}
      </main></div>
    `;
  }
}

if (!customElements.get("sonoff-device-hub")) {
  customElements.define("sonoff-device-hub", DeviceHubPanel);
}
