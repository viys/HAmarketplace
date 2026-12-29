import { LitElement, css, html, nothing, type PropertyValues } from "lit";
import { html as staticHtml, literal } from "lit/static-html.js";

import {
  call, errorCode, haBlueprintsPath, haDevicePath, isBlueprint, isBlueprintLifecycle, isBlueprintPlan, isBlueprintResult,
  isCatalog, isCatalogDeviceDetail, isDashboardCards, isDevice, isHubStatus,
  isCompared, isQuirkApproval, isQuirkPlan, isQuirkStatus, isSeen, isSupportedDevice, list, openHaBlueprintImport, openHaPath,
  type Blueprint, type BlueprintLifecycleStatus, type Catalog, type CatalogDeviceDetail, type Connection,
  type DashboardCard, type Device, type HomeAssistant, type HubStatus, type NewExtension,
  type QuirkAction, type QuirkStatus, type SupportedDevice,
} from "./api";
import {
  hubHref, hubRouteShown, newHubRecordId, parentHubPage, parseHubSearch, readHubRecord,
  sameHubPage, writeHubHistory, type HubPage, type HubRecord,
} from "./hub-route";
import { countLabel, formatLabel, labelsFor, type Label } from "./strings";

// Pick registered elements once so late HA imports cannot replace a focused control.
const nativeTabs = Boolean(customElements.get("ha-tab-group") && customElements.get("ha-tab-group-tab"));
const action = customElements.get("ha-button") ? literal`ha-button` : literal`button`;
const icon = customElements.get("ha-icon-button") ? literal`ha-icon-button` : literal`button`;
const nativeMenu = Boolean(customElements.get("ha-dropdown") && customElements.get("ha-dropdown-item"));
const search = customElements.get("ha-input") ? literal`ha-input` : literal`input`;

// Use a matching pair on the device list, including on older HA versions.
const nativeFields = Boolean(customElements.get("ha-input") && customElements.get("ha-select"));
const deviceSearch = nativeFields ? search : literal`input`;

const entryChevron = html`
  <svg class="entry-chevron" viewBox="0 0 12 20" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
    <path d="m4 5 5 5-5 5"/>
  </svg>`;

// Official HA toolbar icons. Fall back to these paths when the wrapper elements are missing.
const mdiArrowLeft = "M20,11V13H8L13.5,18.5L12.08,19.92L4.16,12L12.08,4.08L13.5,5.5L8,11H20Z";
const mdiArrowRight = "M4,11V13H16L10.5,18.5L11.92,19.92L19.84,12L11.92,4.08L10.5,5.5L16,11H4Z";
const mdiMenu = "M3,6H21V8H3V6M3,11H21V13H3V11M3,16H21V18H3V16Z";
const officialBack = Boolean(customElements.get("ha-icon-button-arrow-prev"));
const officialSidebar = Boolean(customElements.get("ha-menu-button"));
const toolbarIcon = (path: string) => customElements.get("ha-icon-button")
  ? null
  : html`<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d=${path}/></svg>`;

type Page = "list" | "detail" | "cards" | "catalog" | "source";
type SourceMode = "bundled" | "package";
type PackagePreview = {
  token: string; digest: string; built_at?: string; blueprints: number; quirks: number; dashboard: number;
};
type Show = "loading" | "ready" | "reconnecting" | "error";
type DeviceFilters = {
  query: string; integration: "all" | Device["integration"]; status: "all" | "updates" | "new";
};
const DEFAULT_DEVICE_FILTERS: DeviceFilters = { query: "", integration: "all", status: "all" };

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
    devices: { state: true }, supportedDevices: { state: true }, blueprints: { state: true },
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
  };

  declare private packagePreview?: PackagePreview;
  declare private sourceMode: SourceMode;
  declare private sourceBusy: boolean;
  declare private sourceSaving: boolean;

  static styles = css`
    :host {
      --hub-surface: var(--card-background-color, var(--primary-background-color));
      --hub-edge: var(--divider-color, #8887);
      --hub-ink: var(--primary-text-color, #213040);
      --hub-secondary: var(--secondary-text-color, #5c6b79);
      --hub-accent: var(--primary-color, #1975a1);
      --hub-insets: calc(var(--safe-area-inset-top, 0px) + var(--safe-area-inset-bottom, 0px));
      display: flex;
      flex-direction: column;
      /* Fit the app bar to the room left by the HA sidebar. */
      container: hub / inline-size;
      /* Fill the screen inside HA's safe-area padding, so only .content scrolls. */
      height: calc(100vh - var(--hub-insets));
      height: calc(100dvh - var(--hub-insets));
      color: var(--hub-ink);
      background: var(--primary-background-color);
      font-family: var(--ha-font-family-body, inherit);
      font-size: var(--ha-font-size-m, 0.875rem);
      font-weight: var(--ha-font-weight-normal, 400);
      line-height: var(--ha-line-height-normal, 1.6);
      --hub-radius: var(--ha-card-border-radius, var(--ha-border-radius-lg, 12px));
      --hub-control-radius: var(--ha-border-radius-md, 8px);
    }

    /* Scroll below the app bar with the same thin scrollbar as HA pages. */
    .content {
      flex: 1;
      min-height: 0;
      overflow: auto;
      scrollbar-width: thin;
      scrollbar-color: var(--scrollbar-thumb-color, var(--hub-edge)) transparent;
    }

    main {
      box-sizing: border-box;
      width: 100%;
      max-width: min(56rem, 100%);
      margin-inline: auto;
      /* The notice row below the app bar already reserves the top space. */
      padding: 0 clamp(0.85rem, 3vw, 2.5rem) clamp(0.85rem, 2vw, 2rem);
    }
    h1, h2, h3, p { margin: 0; }
    h1, h2, h3 { line-height: var(--ha-line-height-condensed, 1.2); }
    h1, h2 { font-size: var(--ha-font-size-xl, 1.25rem); }
    h1, .detail-groups small { font-weight: var(--ha-font-weight-normal, 400); }
    h2, h3, b, strong, .new-count, .new-badge,
    .supported-owned, .variant-count, .update { font-weight: var(--ha-font-weight-medium, 500); }
    h3, .card b, .supported-product b, .preview-notice strong { font-size: var(--ha-font-size-l, 1rem); }
    h3 { margin: 1.35rem 0 0.55rem; }
    .catalog-foot, .new-badge, .fixture, .supported-owned,
    .variant-count, .detail-groups small { font-size: var(--ha-font-size-s, 0.75rem); }
    .device-filters, .variant-count { font-variant-numeric: tabular-nums; }
    /* Follow the HA app bar, including themes that color it. */
    header {
      box-sizing: border-box;
      --hub-bar: var(--app-header-background-color, var(--hub-surface));
      flex: none;
      position: relative;
      /* HA pads the panel for the status bar. Paint that strip like the bar. */
      --hub-strip: 0 calc(-1 * var(--safe-area-inset-top, 0px)) var(--hub-bar);
      box-shadow: var(--hub-strip);
      transition: box-shadow 180ms ease;
      z-index: 4;
      display: flex;
      align-items: center;
      gap: 0.5rem;
      height: var(--header-height, 56px);
      padding-inline: 36px 12px;
      color: var(--app-header-text-color, var(--hub-ink));
      background: var(--hub-bar);
      border-bottom: var(--app-header-border-bottom, 1px solid var(--hub-edge));
    }
    header.scrolled { box-shadow: var(--hub-strip), var(--ha-box-shadow-s, 0 2px 4px #0003); }
    header:has(.sidebar-toggle, .back-button) {
      padding-inline-start: 12px;
      gap: var(--ha-space-2, 8px);
    }
    header ha-menu-button, header ha-icon-button-arrow-prev {
      display: flex;
      align-items: center;
      color: var(--sidebar-icon-color, var(--app-header-text-color, var(--hub-ink)));
    }
    .actions { display: flex; align-items: center; flex-wrap: wrap; gap: 0.55rem 1rem; }
    header h1 { flex: 1; min-width: 0; }
    header h1, .entry-body .muted, .supported-product b {
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    .muted, .summary, .catalog-foot, .fixture, .detail-groups h3 small { color: var(--hub-secondary); }
    header button:is(.menu-toggle, .sidebar-toggle, .back-button) {
      flex: none;
      width: 48px;
      height: 48px;
      padding: 0;
      display: grid;
      place-items: center;
      border: 0;
      border-radius: 50%;
      background: transparent;
    }
    header svg { display: block; width: 24px; height: 24px; }
    button:is(.menu-toggle, .sidebar-toggle, .back-button):hover:not(:disabled) { background: color-mix(in srgb, currentColor 8%, transparent); }
    /* Older HA builds can use the browser's light-dismiss popover. */
    #more-actions {
      inset: calc(var(--safe-area-inset-top, 0px) + var(--header-height, 56px)) auto auto;
      inset-inline-end: 12px;
      margin: 0;
      max-width: calc(100cqi - 2rem);
      border: 1px solid var(--hub-edge);
      border-radius: var(--hub-control-radius);
      color: var(--hub-ink);
      background: var(--hub-surface);
      box-shadow: var(--ha-box-shadow-m, 0 0.35rem 1rem #0002);
    }
    #more-actions button { display: block; width: 100%; border: 0; }
    #more-actions button:hover { background: var(--primary-background-color, #0001); }
    :where(button, input, select) {
      font: inherit;
      color: inherit;
      box-sizing: border-box;
      border-radius: var(--hub-control-radius);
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
    :is(button, input, select, a):focus-visible {
      outline: 2px solid var(--hub-accent);
      outline-offset: 2px;
    }
    button.primary {
      background: var(--hub-accent);
      color: var(--text-primary-color, #fff);
      border-color: var(--hub-accent);
    }
    button[appearance="plain"]:not(.remove-action) { border: 0; background: transparent; color: var(--hub-accent); padding-inline: 0; }
    ha-alert { display: block; overflow-wrap: anywhere; }
    ha-alert:not(:defined) { padding: 0.75rem; background: var(--hub-surface); }
    ha-alert[alert-type="error"]:not(:defined) { color: var(--error-color, var(--hub-ink)); }
    .catalog-foot {
      margin-top: 1.75rem;
      padding-top: 0.85rem;
      border-top: 1px solid var(--hub-edge);
    }
    .notice { min-height: 1.6rem; margin-block: 0.35rem; }
    .catalog-source {
      display: grid;
      gap: 1.25rem;
      width: min(100%, 44rem);
      margin-top: 0.35rem;
      overflow-wrap: anywhere;
    }
    .catalog-source fieldset, .catalog-source > label { min-width: 0; }
    .catalog-source fieldset { margin: 0; padding: 0; border: 0; }
    .catalog-source legend { padding: 0; margin-bottom: 0.45rem; color: var(--hub-secondary); }
    .catalog-source ha-tab-group { min-width: 0; }
    .catalog-source ha-tab-group-tab { flex: 1 1 0; min-width: 0; }
    .catalog-source ha-tab-group-tab::part(base) {
      display: flex;
      justify-content: center;
      gap: var(--ha-space-2, 8px);
      padding-inline: 0.5rem;
      white-space: normal;
      text-align: center;
    }
    .catalog-source ha-icon { flex: none; --mdc-icon-size: 20px; }
    .source-choices { display: flex; flex-wrap: wrap; gap: 0.5rem 1.25rem; }
    .source-choices input { accent-color: var(--hub-accent); }
    .catalog-source > label { display: grid; gap: 0.45rem; }
    .catalog-source input[type="file"] { width: 100%; min-height: 2.75rem; }
    .package-current { display: grid; gap: 0.2rem; }
    input.search, .device-tools select {
      max-width: 100%;
      min-height: 2.65rem;
      border: 1px solid var(--hub-edge);
      background: var(--hub-surface);
      padding: 0.4rem 0.75rem;
    }
    /* Filtering can remove the vertical scrollbar on desktop. */
    .content:has(.device-tools) { scrollbar-gutter: stable; }
    main:has(.device-tools) { container-type: inline-size; }
    .device-tools, .device-filters, .device-fields, .device-nav, .supported-tools {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 0.65rem;
    }
    .device-tools, .device-nav, .supported-tools { justify-content: space-between; margin-bottom: 1rem; }
    /* Let long translations move the fields together to a full-width row. */
    .device-tools { align-items: flex-end; }
    .device-fields { align-items: flex-start; min-width: 0; flex: 1 1 22rem; }
    .device-fields ha-select { max-width: 100%; }
    .device-fields .search { flex: 1 1 8rem; min-width: 0; }
    .device-filters { gap: 0.3rem; min-width: 0; }
    .device-filters:has(ha-tab-group) { flex-wrap: nowrap; }
    .device-filters ha-tab-group-tab::part(base) { padding-inline: 0.75em; }
    .clear-filters { flex: none; }
    .clear-filters ha-icon { display: none; }
    /* Reserve the localized reset action's space without making it focusable. */
    .device-filters [inert] { visibility: hidden; }
    .device-filters ha-tab-group { min-width: 0; max-width: 100%; }
    .device-filters button[aria-pressed] {
      border: 0;
      border-radius: 0;
      padding-inline: 0.6rem;
      background: transparent;
      color: var(--hub-secondary);
    }
    .device-filters button[aria-pressed="true"] {
      color: var(--hub-accent);
      box-shadow: inset 0 -2px currentColor;
    }
    .device-filters .variant-count {
      /* Reserve three tabular digits so filtering cannot change the wrap point. */
      display: inline-block;
      margin-inline-start: 0.35rem;
      min-inline-size: 3.1ch;
      padding: 0 0.25rem;
      text-align: center;
      background: color-mix(in srgb, currentColor 10%, transparent);
    }
    @container (width > 48rem) {
      /* Use the select's visible height, excluding the input's empty helper area. */
      .device-fields:has(ha-select) { flex-wrap: nowrap; }
      .device-fields ha-input { contain: size; align-self: stretch; }
      .device-fields ha-select { max-width: 60%; }
    }
    @container (max-width: 48rem) {
      .device-tools { flex-flow: column-reverse nowrap; align-items: stretch; gap: 0.45rem; }
      .device-fields { flex: auto; }
      .device-filters ha-tab-group-tab { flex: 1 0 auto; }
      .device-filters ha-tab-group-tab::part(base) { display: flex; justify-content: center; padding-inline: 0.5em; }
      .device-filters .variant-count { margin-inline-start: 0.25rem; }
      .clear-filters { margin-inline-start: auto; }
      .clear-filters:has(ha-icon:defined) span { display: none; }
      .clear-filters ha-icon:defined { display: inline-flex; --mdc-icon-size: 1.35rem; }
    }
    @container (max-width: 28rem) {
      .device-filters ha-tab-group-tab::part(base) {
        font-size: var(--ha-font-size-s, 0.75rem);
        padding-inline: 0.25em;
      }
    }
    @container (max-width: 27rem) {
      .supported-count, .entry-chevron { font-size: var(--ha-font-size-s, 0.75rem); }
    }
    /* When the fields stack, keep all three tabs visible below the reset action. */
    @container (max-width: 25rem) {
      .device-tools:has(ha-tab-group) {
        display: grid;
        grid-template-columns: minmax(0, 1fr) auto;
        align-items: center;
      }
      .device-tools:has(ha-tab-group) :is(.device-fields, .device-filters) { display: contents; }
      .device-tools ha-tab-group { grid-area: 3 / 1 / 4 / -1; }
      .device-tools:has(ha-tab-group) .search { grid-area: 1 / 1 / 2 / -1; }
      .device-tools:has(ha-tab-group) .clear-filters { grid-area: 2 / 2; }
    }
    @container (max-width: 22rem) {
      .device-fields :is(select, ha-select) { width: 100%; }
    }
    .entries { list-style: none; margin: 0; padding: 0; }
    main > .entries li + li, main > section > .card + .card { margin-top: 0.55rem; }
    .card {
      width: 100%;
      display: flex;
      gap: 0.75rem 1rem;
      justify-content: space-between;
      box-sizing: border-box;
      flex-wrap: wrap;
      align-items: flex-start;
      padding: clamp(0.8rem, 1.5vw, 1.05rem) clamp(0.85rem, 1.8vw, 1.15rem);
      border: 1px solid var(--hub-edge);
      border-radius: var(--hub-radius);
      background: var(--hub-surface);
    }
    .card > div:first-child { flex: 1 1 12rem; min-width: 0; overflow-wrap: anywhere; }
    .entry-body { overflow-wrap: anywhere; flex: 1 1 auto; min-width: 0; }
    .card b { display: block; }
    .entry-body .muted { display: block; }
    .card-description {
      margin: 0.35rem 0 0;
      color: var(--hub-secondary);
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
    .entry-chevron { flex: none; width: 0.75em; height: 1.25em; color: var(--hub-secondary); }
    .entry-chevron:dir(rtl) { transform: scaleX(-1); }
    .card pre {
      display: block;
      width: 100%;
      margin: 0.55rem 0 0;
      padding: 0.55rem 0.7rem;
      box-sizing: border-box;
      overflow-x: auto;
      white-space: pre;
      border-radius: var(--hub-control-radius);
      background: var(--primary-background-color, #0002);
      font: var(--ha-font-size-s, 0.75rem)/var(--ha-line-height-normal, 1.6) monospace;
    }
    .update { color: var(--hub-accent); font-style: normal; }
    .new-count, .new-badge {
      color: color-mix(in srgb, var(--success-color, #159673) 60%, var(--hub-ink));
      white-space: nowrap;
    }
    .new-badge {
      display: inline-block;
      margin-inline-start: 0.5rem;
      padding: 0.08rem 0.4rem;
      border-radius: var(--hub-control-radius);
      background: color-mix(in srgb, var(--success-color, #159673) 13%, var(--hub-surface));
      vertical-align: middle;
    }
    .fixture { margin-top: 0.25rem; }
    .card .actions {
      margin-top: 0.65rem;
      width: 100%;
      justify-content: flex-end;
      flex: 1 1 auto;
    }
    .actions > * { max-width: 100%; overflow-wrap: anywhere; }
    .product-image {
      display: block;
      flex: none;
      width: 3.25rem;
      aspect-ratio: 1;
      color: var(--hub-accent);
    }
    .product-image :is(img, svg) { display: block; width: 100%; height: 100%; object-fit: contain; }
    .entry.card {
      align-items: center;
      flex-wrap: nowrap;
      column-gap: clamp(0.55rem, 2.5vw, 1rem);
    }
    .entry-body .device-counts { white-space: normal; display: flex; flex-wrap: wrap; column-gap: 0.8rem; }
    .device-counts > span { position: relative; }
    /* The row clips the separator at the start of each wrapped line. */
    .device-counts > span + span::before {
      content: "·";
      position: absolute;
      inset-inline-start: -0.8rem;
      width: 0.8rem;
      text-align: center;
      color: var(--hub-secondary);
    }
    /* Size the grid and both detail views to the room left by the HA sidebar. */
    main:has(.supported-tools, .detail-layout) {
      max-width: 70rem;
      padding-inline: clamp(0.85rem, 3%, 2.5rem);
      container-type: inline-size;
    }
    .supported-tools { gap: 0.75rem; }
    .supported-tools .search { width: min(100%, 20rem); }
    /* Exclude the empty HA hint row when centering the model summary. */
    .supported-tools ha-input { margin-block-end: calc(-1 * var(--ha-space-2, 8px)); }
    .supported-grid {
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(13rem, 1fr));
      gap: 1rem;
      margin: 0;
      padding: 0;
      list-style: none;
    }
    .supported-product {
      display: flex;
      flex-direction: column;
      width: 100%;
      height: 100%;
      padding: 1rem;
      border-radius: var(--hub-radius);
      overflow-wrap: anywhere;
      gap: 0.35rem;
    }
    .supported-art {
      display: grid;
      place-items: center;
      grid-template-rows: minmax(1.2rem, auto) 1fr;
      min-height: 7.5rem;
      color: var(--hub-accent);
    }
    .supported-art .product-image {
      grid-row: 2;
      width: 5.5rem;
      max-width: 100%;
    }
    .supported-owned {
      justify-self: start;
      color: color-mix(in srgb, var(--success-color, #28a584) 70%, var(--hub-ink));
    }
    .supported-title {
      display: flex;
      align-items: center;
      gap: 0.45rem;
      min-width: 0;
    }
    /* Center the visible cap height without shifting the HA button or its hit area. */
    ha-button > span, .variant-count { text-box: trim-both cap alphabetic; }
    ha-button > span { display: block; }
    .variant-count {
      flex: none;
      min-block-size: 1lh;
      align-content: center;
      padding: 0.1rem 0.4rem;
      border-radius: 1rem;
      background: color-mix(in srgb, var(--hub-ink) 9%, transparent);
    }
    .supported-integrations, .supported-count { display: flex; align-items: center; }
    .supported-integrations { flex-wrap: wrap; gap: 0.25rem 0.8rem; margin-bottom: 0.5rem; }
    .supported-integrations span::before {
      content: "";
      display: inline-block;
      width: 0.42rem;
      height: 0.42rem;
      margin-inline-end: 0.35rem;
      border-radius: 50%;
      vertical-align: 0.1em;
    }
    .supported-integrations .zha::before { background: #ec0444; }
    .supported-integrations .mqtt::before { background: #ffc038; }
    .supported-count {
      gap: 0.35em;
      margin-top: auto;
      padding-top: 0.65rem;
      border-top: 1px solid var(--hub-edge);
    }
    .supported-count .update { flex: none; --mdc-icon-size: 1.25em; }
    .supported-count .entry-chevron { margin-inline-start: auto; }
    @container (max-width: 41rem) {
      .supported-tools .search { width: 100%; }
      .supported-grid {
        grid-template-columns: repeat(2, minmax(0, 1fr));
        gap: 0.65rem;
      }
      .supported-product { padding: 0.75rem; }
      .supported-art { min-height: 6rem; }
      .supported-art .product-image { width: 4.5rem; }
      .supported-integrations { column-gap: 0.55rem; }
      .supported-integrations span::before { display: none; }
    }
    @container (max-width: 18rem) {
      .supported-grid { grid-template-columns: minmax(0, 1fr); }
    }
    .device-nav { gap: 0.5rem; margin-bottom: 0.75rem; }
    .device-nav button { display: inline-flex; align-items: center; gap: 4px; }
    .device-nav svg { width: 18px; height: 18px; }
    @media (min-width: 48rem) {
      .card {
        flex-wrap: nowrap;
        align-items: center;
      }
      .card .actions {
        margin-top: 0;
        width: auto;
        flex: 0 0 auto;
      }
    }
    /* Lists start with the notice row, which keeps its height so messages do not move them. */
    main:has(.device-tools, .supported-tools) > .notice { margin-block: 0; }
    /* Keep the grouped rows local to details. Installed cards share the same markup. */
    .detail-layout, .detail-groups {
      display: grid;
      grid-template-columns: minmax(0, 1fr);
      align-items: start;
      gap: 1.35rem;
      overflow-wrap: anywhere;
    }
    .detail-layout {
      --detail-accent: color-mix(in srgb, var(--hub-accent) 68%, var(--hub-ink));
      --detail-tint: color-mix(in srgb, var(--hub-accent) 11%, var(--hub-surface));
      margin-top: 0.35rem;
    }
    .device-hero {
      display: grid;
      grid-template-columns: min(30%, 6.5rem) minmax(0, 1fr);
      align-items: center;
      gap: 1rem;
      padding: 0.9rem;
    }
    .device-hero:not(:defined) {
      border: 1px solid var(--hub-edge);
      border-radius: var(--hub-radius);
      background: var(--hub-surface);
    }
    .device-hero .product-image { width: 100%; }
    .device-hero p { margin-top: 0.25rem; }
    .device-hero h2 { min-width: 0; overflow-wrap: anywhere; }
    .device-hero .model-aliases { margin-top: 0.15rem; }
    .device-hero .supported-integrations { margin: 0.45rem 0 0; }
    .device-hero .supported-integrations span::before { display: inline-block; }
    .device-hero .supported-owned { display: block; margin-top: 0.55rem; }
    .device-hero .detail-link { display: inline-block; padding-block: 0.45rem; }
    .detail-groups h3 {
      display: flex;
      align-items: baseline;
      flex-wrap: wrap;
      gap: 0.1rem 0.55rem;
      margin: 0 0 0.65rem;
    }
    .preview-notice strong { display: block; }
    .status-unavailable { color: color-mix(in srgb, var(--warning-color, #f90) 48%, var(--hub-ink)); }
    .blueprint-guide { margin: -0.35rem 0 0.75rem; color: var(--hub-secondary); }
    .detail-link {
      color: var(--detail-accent);
      text-decoration-color: color-mix(in srgb, currentColor 45%, transparent);
      text-underline-offset: 0.18em;
    }
    .detail-link:hover { text-decoration-color: currentColor; }
    .remove-action { margin-inline-start: auto; }
    button.remove-action { color: var(--error-color, var(--hub-ink)); }
    .detail-groups .card {
      display: grid;
      grid-template-columns: auto minmax(0, 1fr);
      align-items: start;
      gap: 0.7rem;
      padding: 1rem;
      border-radius: 0;
    }
    .detail-groups .card:first-of-type { border-radius: var(--hub-radius) var(--hub-radius) 0 0; }
    .detail-groups .card:last-of-type { border-end-start-radius: var(--hub-radius); border-end-end-radius: var(--hub-radius); }
    .detail-groups .card + .card { border-top: 0; }
    .detail-groups .card b { text-wrap: balance; }
    .detail-groups .card-meta { color: var(--hub-secondary); gap: 0.25rem 0.65rem; }
    .detail-groups .card p { margin-top: 0.45rem; }
    .detail-groups .card a { white-space: normal; }
    .detail-groups .card ha-alert { margin-top: 0.45rem; }
    .detail-groups .installed { color: color-mix(in srgb, var(--success-color, #28a584) 58%, var(--hub-ink)); }
    .detail-groups .update { color: var(--detail-accent); }
    .detail-icon {
      --mdc-icon-size: 1.3rem;
      padding: 0.55rem;
      border-radius: var(--hub-control-radius);
      color: var(--hub-accent);
      background: var(--detail-tint);
    }
    .supported-owned ha-icon, .card-meta ha-icon, .detail-link ha-icon, .preview-notice ha-icon {
      --mdc-icon-size: 1.15em;
    }
    .detail-groups .card .actions {
      grid-column: 2;
      justify-content: flex-start;
      gap: 0.5rem;
      margin: 0;
    }
    .detail-groups .actions:not(:has(> *)) { display: none; }
    @container (min-width: 34rem) {
      .detail-groups .card {
        grid-template-columns: auto minmax(0, 1fr) auto;
        column-gap: 1rem;
        padding: 1.2rem;
      }
      .detail-groups .card div.actions { grid-column: 3; align-self: center; width: auto; }
    }
    @container (min-width: 56rem) {
      .detail-layout { grid-template-columns: min(29%, 19rem) minmax(0, 1fr); gap: 1.5rem; }
      .device-hero { grid-template-columns: minmax(0, 1fr); padding: 1.25rem; gap: 1.25rem; }
      .device-hero .product-image { height: 12rem; aspect-ratio: auto; }
    }
    @media (prefers-reduced-motion: reduce) { header { transition: none; } }
  `;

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
  declare private blueprints: Blueprint[];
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
  private connection?: Connection;
  private sequence = 0;
  private selection = 0;
  private badgeObserver?: IntersectionObserver;
  private newDetail?: { selection: number; submitted: Set<NewExtension> };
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
    this.blueprints = [];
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

  /** Catalog models for the open Supported product, if a row or detail is loaded. */
  private catalogModels() {
    return this.catalogDetail?.model ?? this.catalogDevice?.model;
  }

  /** Prefer the Supported search hit, otherwise the first catalog model. */
  private catalogLabel(models = this.catalogModels()) {
    if (!models?.length) return undefined;
    const term = this.supportedQuery.trim().toLowerCase();
    return (term && models.find((model) => model.toLowerCase().includes(term))) || models[0];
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
      const catalog = await call(hass, "get_catalog_status", isCatalog);
      // Startup can finish without a verified catalog. Keep Retry available.
      if (catalog.freshness === "missing") throw new Error("missing catalog");
      // Home Assistant can write a Blueprint while this panel is gone. Re-read
      // installed files against the catalog already in memory before drawing.
      await Promise.all([call(hass, "compare_extension_updates", isCompared), this.pendingSeen]);
      if (sequence !== this.sequence) return;
      const [devices, supportedDevices, blueprints] = await Promise.all([
        list(hass, "list_devices", isDevice),
        list(hass, "list_supported_devices", isSupportedDevice),
        list(hass, "list_extensions", isBlueprint),
      ]);
      if (sequence !== this.sequence) return;
      this.catalog = catalog;
      this.devices = devices;
      this.supportedDevices = supportedDevices;
      this.blueprints = blueprints;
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

  /** Render mutually exclusive source choices and only the active input. */
  private renderCatalogSource() {
    const t = this.text;
    const preview = this.packagePreview;
    const catalog = this.catalog;
    // Display the wire second unchanged regardless of browser timezone.
    const utc = (value?: string | null) => value ? value.replace("T", " ").replace("Z", " UTC") : t.packageUnknown;
    const sameSource = this.sourceMode === catalog?.source_mode;
    const packageActive = sameSource && this.sourceMode === "package";
    const canSave = this.sourceSaving || !!preview ||
      (!sameSource && (this.sourceMode === "bundled" || !!catalog?.package_digest));
    const saveLabel = this.sourceMode === "package" ? (preview ? t.packageConfirm : t.sourceUsePackage)
      : t.sourceUseBundled;
    const modes = [["bundled", t.sourceBundled], ["package", t.sourcePackage]] as const;
    // HA announces the initial tab too. Only a real change cancels the pending preview.
    const selectSource = (mode: SourceMode) => {
      if (this.sourceBusy || mode === this.sourceMode) return;
      this.discardPreview();
      this.sourceMode = mode;
      this.announcement = undefined;
    };
    return html`
      <form class="catalog-source" aria-label=${t.catalogSource} @submit=${this.saveCatalogSource}>
        ${nativeTabs ? html`
          <ha-tab-group tab-only .active=${this.sourceMode} aria-label=${t.catalogSource}
            @wa-tab-show=${(event: CustomEvent<{ name: SourceMode }>) => selectSource(event.detail.name)}>
            ${modes.map(([mode, label]) => html`
              <ha-tab-group-tab slot="nav" panel=${mode} ?disabled=${this.sourceBusy}>
                <ha-icon icon=${mode === "bundled" ? "mdi:package-variant-closed" : "mdi:folder-zip-outline"}
                  aria-hidden="true"></ha-icon>
                <span>${label}</span>
              </ha-tab-group-tab>`)}
          </ha-tab-group>` : html`
          <fieldset ?disabled=${this.sourceBusy}>
            <legend>${t.catalogSource}</legend>
            <div class="source-choices">
              ${modes.map(([mode, label]) => html`
                <label><input type="radio" name="catalog-source" .value=${mode}
                  .checked=${this.sourceMode === mode} @change=${() => selectSource(mode)}>${label}</label>`)}
            </div>
          </fieldset>`}
        ${this.sourceMode === "package" && (catalog?.package_digest || catalog?.imported_at) ? html`
          <div class="package-current">
            <div class="muted">${t.packageBuilt} · ${utc(catalog?.package_built_at ?? (catalog?.source_mode === "package" ? catalog?.built_at : null))}</div>
            <div class="muted">${t.packageImported} · ${utc(catalog?.imported_at)}${catalog?.package_digest ? html` · ${catalog.package_digest.slice(0, 12)}` : ""}</div>
            ${packageActive && !catalog?.package_digest ? html`<ha-alert alert-type="warning">${t.packageMissing}</ha-alert>` : null}
          </div>` : sameSource ? html`
          <div class="muted">${t.packageBuilt} · ${utc(catalog?.built_at)}</div>` : null}
        ${this.sourceMode === "package" ? html`
          <label>${catalog?.package_digest && !preview ? t.packageReplace : t.packageUpload}
            <input type="file" accept=".zip" ?disabled=${this.sourceBusy} @change=${this.previewZip}></label>
          ${preview ? html`<div>
            <b>${t.packageBuilt} · ${utc(preview.built_at)} · ${preview.digest.slice(0, 12)}</b>
            <p>${formatLabel(t.packagePreviewCounts, preview)}</p>
            <ha-alert alert-type="warning">${t.packageWarning}</ha-alert>
          </div>` : null}` : null}
        ${canSave ? staticHtml`
          <div class="actions">
            <${action} type="submit" class="primary" ?disabled=${this.sourceBusy}>
              <span>${this.sourceSaving ? t.sourceSaving : saveLabel}</span>
            </${action}>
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

  /** Return to the searchable list without clearing the current filter. */
  private async backToList() {
    const selection = ++this.selection;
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
    // Detail reads installed files directly. The list badges do not, so compare first.
    const hass = this.hass;
    if (!hass || !this.connection?.connected) return;
    try {
      await Promise.all([call(hass, "compare_extension_updates", isCompared), this.pendingSeen]);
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

  /** Format installed/available SemVer for list and detail rows. */
  private formatVersions(
    installed: string | null | undefined, available: string | null | undefined, update: boolean,
  ) {
    if (update && installed && available) return `${installed} ${this.page === "cards" ? "->" : "→"} ${available}`;
    return installed ?? available ?? null;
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
      const [matches] = await Promise.all([
        list(this.hass, "list_extensions", isBlueprint, { device_id: device.id }),
        this.loadDashboardCards(selection).catch(() => { incomplete = true; }),
      ]);
      if (selection !== this.selection) return;
      this.deviceMatches = matches;
      await this.loadBlueprintStatuses(matches);
      if (selection !== this.selection) return;
      if (device.integration === "zha") {
        const quirks = await call(this.hass, "get_quirk", isQuirkStatus, { device_id: device.id })
          .catch(() => { incomplete = true; return { quirk: null }; });
        if (selection !== this.selection) return;
        this.quirk = quirks.quirk ?? undefined;
      }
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

  /** Tag only newly available rows that loaded successfully for this device. */
  private renderNewBadge(type: NewExtension["type"], id: string) {
    if (this.page !== "detail" || !this.device?.new_extensions?.some(item => item.type === type && item.id === id)) {
      return null;
    }
    return html`<span class="new-badge" data-type=${type} data-id=${id}>${this.text.newBadge}</span>`;
  }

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
      await this.loadBlueprintStatuses(this.deviceMatches);
      if (selection !== this.selection) return;
      await this.loadDashboardCards(selection).catch(() => { incomplete = true; });
      if (selection !== this.selection) return;
      if (detail.quirks.length) {
        const quirks = await call(this.hass, "get_quirk", isQuirkStatus, {
          extension_id: detail.quirks[0].id,
        }).catch(() => { incomplete = true; return { quirk: null }; });
        if (selection !== this.selection) return;
        this.quirk = quirks.quirk ?? undefined;
      }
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

  /** Local ZIP updates require a newer version. Preserve digest-based remote releases. */
  private canUpdateCard(card: DashboardCard) {
    return card.state === "installed" && card.owned && !card.withdrawn &&
      card.update_available;
  }

  /** Confirm the exact version displayed and reload the current card state. */
  private async changeDashboardCard(card: DashboardCard, remove: boolean) {
    if (!this.hass || this.cardBusy) return;
    const deviceId = this.page === "detail" ? this.device?.id : undefined;
    const catalogDeviceId = this.page === "catalog" ? this.catalogDevice?.id : undefined;
    // Confirm the packaged module version displayed for this card.
    const canInstall = !remove && (card.state === "available" || this.canUpdateCard(card))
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

  /** Use the same actions and status in device, catalog, and installed-card views. */
  private renderDashboardCards() {
    if (!this.cards.length) return null;
    const t = this.text;
    const detail = this.page === "detail" || this.page === "catalog";
    const heading = detail ? t.detailCards : t.dashboardCards;
    return html`<section aria-label=${heading}>
      <h3>${heading}</h3>
      ${this.cards.map((card) => {
        const integrations = this.page === "catalog"
          ? this.catalogDetail?.dashboard.find((item) => item.id === card.id)?.integrations
          : undefined;
        const version = this.formatVersions(
          card.installed_version, card.available_version, !!card.update_available,
        );
        return html`<article class="card">
        ${detail ? html`
          <ha-icon class="detail-icon" icon="mdi:view-dashboard-outline" aria-hidden="true"></ha-icon>` : null}
        <div>
          <b>${card.title}${card.installable === false ? null : this.renderNewBadge("dashboard_card", card.id)}</b>
          ${card.description ? html`<p class="card-description">${card.description}</p>` : null}
          <div class="card-meta">
            ${detail && card.state === "installed" ? html`<span class="installed"><ha-icon icon="mdi:check" aria-hidden="true"></ha-icon> ${t.quirkInstalled}</span>` : null}
            ${detail && card.state === "available" && card.installable === false ? html`<span>${t.notAvailable}</span>` : null}
            ${detail && card.update_available ? html`<span class="update"><ha-icon icon="mdi:arrow-up-circle" aria-hidden="true"></ha-icon> ${t.updateAvailable}</span>` : null}
            ${integrations?.length ? html`
              <span class="muted">${integrations.map((item) => item === "mqtt" ? "Zigbee2MQTT" : "ZHA").join(" · ")}</span>
            ` : null}
            ${version ? html`<span class="muted">${version}</span>` : null}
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
          ${card.state === "yaml_pending" ? staticHtml`
            <${action} appearance="outlined" @click=${() => this.loadDashboardCards()}>
              <span>${t.retry}</span>
            </${action}>` : null}
          ${detail && card.state === "available"
            && card.installable !== false && !this.catalog?.local_preview ? staticHtml`
            <${action} class="primary" appearance="filled" ?disabled=${this.cardBusy} @click=${() => this.changeDashboardCard(card, false)}>
              <span>${t.quirkInstall}</span>
            </${action}>` : null}
          ${detail && this.canUpdateCard(card) && card.installable !== false && !this.catalog?.local_preview ? staticHtml`
            <${action} class="primary" ?disabled=${this.cardBusy} @click=${() => this.changeDashboardCard(card, false)}>
              <span>${t.quirkUpdate}</span>
            </${action}>` : null}
          ${card.owned && card.state !== "yaml_pending" ? staticHtml`
            <${action} type="button" class="remove-action" variant="danger" appearance="plain" ?disabled=${this.cardBusy} @click=${() => this.changeDashboardCard(card, true)}>
              <span>${t.quirkRemove}</span>
            </${action}>` : null}
        </div>
      </article>`;
      })}
    </section>`;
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
    const model = this.page === "catalog" ? this.catalogLabel() ?? this.quirk.device_model : this.quirk.device_model;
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

  /** Keep modified clicks native and save the current Hub entry before leaving. */
  private followDetailLink(event: MouseEvent) {
    if (event.defaultPrevented || event.button || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    const link = event.currentTarget as HTMLAnchorElement;
    this.persistCurrentRecord();
    openHaPath(link.pathname + link.search);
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

  /**
   * Import / Update → official import page (Override when present).
   * Linked name → select the installed file in HA to create an automation.
   * Delete → confirm and remove through the Hub lifecycle.
   */
  private renderBlueprints() {
    const t = this.text;
    if (!this.deviceMatches.length) return null;
    const canUseBlueprint = this.deviceMatches.some((item) =>
      !item.test_only && this.blueprintStatuses[item.id]?.imported);
    return html`
      <section aria-label=${t.blueprints}>
        <h3>${t.blueprints} <small>${t.blueprintKind}</small></h3>
        ${canUseBlueprint ? html`<p class="blueprint-guide">${t.blueprintGuide}</p>` : null}
        <ul class="entries">${this.deviceMatches.map((item) => {
          const status = this.blueprintStatuses[item.id];
          const platforms = this.page === "catalog"
            ? this.catalogDetail?.blueprints.find((entry) => entry.id === item.id)?.integrations
            : undefined;
          const link = status?.imported && !item.test_only ? haBlueprintsPath(status.path) : null;
          const imported = status?.imported;
          const missing = !item.test_only && !status;
          const canOpenOfficial = !item.test_only && !!status?.source_url && !this.catalog?.local_preview;
          const versions = status ? this.formatVersions(
            status.installed_version, status.available_version, status.update_available,
          ) : null;
          return html`<li class="card">
            <ha-icon class="detail-icon" icon="mdi:robot-outline" aria-hidden="true"></ha-icon>
            <div>
              <b>${link && !this.blueprintBusy ? html`
                <a class="detail-link" href=${link} @click=${this.followDetailLink}>${item.name}&nbsp;<ha-icon icon="mdi:arrow-top-right" aria-hidden="true"></ha-icon></a>` : item.name}${status ? this.renderNewBadge("blueprint", item.id) : null}</b>
              <div class="card-meta">
                ${platforms?.length ? html`<span class="muted">${platforms.map((p) => p === "mqtt" ? "Z2M" : "ZHA").join(" · ")}</span>` : null}
                ${missing ? html`<span role="status" class=${status === null ? "" : "status-unavailable"}>
                  ${status === null ? t.blueprintChecking : t.blueprintUnavailable}
                </span>` : imported ? html`<span class="installed"><ha-icon icon="mdi:check" aria-hidden="true"></ha-icon> ${t.installed}</span>` : t.blueprintNotImported}
                ${link && !status?.path?.trim() ? html`<span>${t.blueprintSearch} ${item.id}.yaml</span>` : null}
                ${status?.update_available ? html`<span class="update"><ha-icon icon="mdi:arrow-up-circle" aria-hidden="true"></ha-icon> ${t.updateAvailable}</span>` : null}
                ${versions ? html`<span>${versions}</span>` : null}
              </div>
              ${item.test_only ? html`<div class="fixture">${t.synthetic}</div>` : null}
            </div>
            <div class="actions">
              ${missing ? staticHtml`
                <${action} appearance="outlined" type="button" ?disabled=${status === null}
                  @click=${() => this.loadBlueprintStatuses([item])}><span>${t.retry}</span></${action}>` : null}
              ${!imported && canOpenOfficial ? staticHtml`
                <${action} class="primary" appearance="filled" ?disabled=${this.blueprintBusy}
                  @click=${() => this.openOfficialImport(item.id)}><span>${t.import}</span></${action}>` : null}
              ${imported && status?.update_available && canOpenOfficial ? staticHtml`
                <${action} class="primary" ?disabled=${this.blueprintBusy}
                  @click=${() => this.openOfficialImport(item.id)}><span>${t.blueprintReimport}</span></${action}>` : null}
              ${imported && !item.test_only ? staticHtml`
                <${action} type="button" class="remove-action" variant="danger" appearance="plain" ?disabled=${this.blueprintBusy}
                  @click=${() => this.deleteBlueprint(item)}><span>${t.blueprintRemove}</span></${action}>` : null}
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
    const canStage = item.state === "idle";
    const writeDisabled = !item.zha_configured || this.quirkWorking;
    const present = !!item.installed_version;
    const versions = this.formatVersions(item.installed_version, item.available_version, item.update_available);
    const message = this.quirkError ? t[this.quirkError] :
      item.state === "recovery_required" ? t.quirkRecovery :
      item.state === "busy" ? t.quirkBusy :
      item.legacy_installed ? t.quirkLegacy : "";
    return html`
      <section aria-label=${t.quirks}>
        <h3>${t.quirks} <small>${t.quirkKind}</small></h3>
        <div class="card">
          <ha-icon class="detail-icon" icon="mdi:puzzle-outline" aria-hidden="true"></ha-icon>
          <div>
            <b>${this.device?.model ?? this.catalogLabel() ?? item.device_model}${this.renderNewBadge("zha_quirk", item.extension_id)}</b>
            <div class="card-meta">
              ${present ? html`<span class="installed"><ha-icon icon="mdi:check" aria-hidden="true"></ha-icon> ${t.quirkInstalled}</span>` : t.quirkNotInstalled}
              ${item.update_available ? html`<span class="update"><ha-icon icon="mdi:arrow-up-circle" aria-hidden="true"></ha-icon> ${t.updateAvailable}</span>` : null}
              ${versions ? html`<span>${versions}</span>` : null}
            </div>
            ${!item.zha_configured ? html`<p role="status" class="notice">${t.quirkRequiresZha}</p>` : null}
            ${this.quirkError ? html`<ha-alert alert-type="error">${message}</ha-alert>`
              : message ? html`<p role="status" class="notice">${message}</p>` : null}
            ${this.quirkRestart ? html`
              <ha-alert class="restart-notice" alert-type="info">${t.quirkApplyRestart}</ha-alert>` : null}
          </div>
          <div class="actions">
            ${canStage && !present && !this.catalog?.local_preview ?
              staticHtml`<${action} class="primary" appearance="filled" ?disabled=${writeDisabled}
                @click=${() => this.changeQuirk("install")}><span>${t.quirkInstall}</span></${action}>` : null}
            ${canStage && present && item.update_available && !this.catalog?.local_preview ?
              staticHtml`<${action} class="primary" ?disabled=${writeDisabled}
                @click=${() => this.changeQuirk("update")}><span>${t.quirkUpdate}</span></${action}>` : null}
            ${canStage && present ?
              staticHtml`<${action} type="button" class="remove-action" variant="danger" appearance="plain" ?disabled=${this.quirkWorking}
                @click=${() => this.changeQuirk("remove")}><span>${t.quirkRemove}</span></${action}>` : null}
          </div>
        </div>
      </section>
    `;
  }

  /** Keep a fixed slot and the same decorative fallback in every device view. */
  private renderProductImage(id?: string) {
    const url = id && this.productImages.get(id);
    return html`
      <span class="product-image" data-image=${id ?? ""} aria-hidden="true">
        ${url ? html`<img src=${url} alt="">` : html`
          <svg viewBox="0 0 96 96" fill="currentColor">
            <ellipse cx="48" cy="81" rx="30" ry="5" opacity=".08"/>
            <path d="M48 12 80 29 48 46 16 29Z" opacity=".08"/>
            <path d="M16 29 48 46V82L16 65Z" opacity=".16"/>
            <path d="M80 29 48 46V82L80 65Z" opacity=".28"/>
            <path d="M48 12 80 29V65L48 82 16 65V29ZM16 29 48 46 80 29M48 46V82"
              fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round" opacity=".6"/>
            <path d="M25 49 35 54" stroke="currentColor" stroke-width="3" stroke-linecap="round"/>
          </svg>`}
      </span>
    `;
  }

  /** Share the layout and group order while keeping device and model data distinct. */
  private renderDetail() {
    const t = this.text;
    const device = this.page === "detail" ? this.device : undefined;
    // HA may remove a device while its Hub detail is open. Offline devices stay registered.
    const registry = this.hass?.devices;
    const devicePath = device && (!registry || Object.hasOwn(registry, device.id)) ? haDevicePath(device.id) : null;
    const row = this.catalogDevice;
    const detail = this.catalogDetail;
    if (!device && !row && !detail) return null;
    // Supported can show the selected row before the full model response arrives.
    const models = device ? undefined : detail?.model ?? row?.model;
    const title = device ? device.name : this.catalogLabel(models);
    const subtitle = device ? device.model ?? t.unknown : detail?.manufacturer ?? row?.manufacturer;
    const integrations = device ? [device.integration] : detail?.integrations ?? row?.integrations ?? [];
    const imageId = device ? this.deviceImageIds.get(device.id) : row?.image_id;
    const empty = !this.deviceMatches.length && !this.quirk && !this.cards.length;
    return html`
      <div class="detail-layout">
        <ha-card class="device-hero" role="complementary">
          ${this.renderProductImage(imageId)}
          <div>
            ${device ? html`<h2>${title}</h2>` : html`
              <div class="supported-title" title=${models?.join(" / ") ?? ""}>
                <h2>${title}</h2>
                ${models && models.length > 1 ? html`<span class="variant-count muted">+${models.length - 1}</span>` : null}
              </div>
              ${models && models.length > 1 ? html`
                <!-- Keep aria-expanded on the focusable button. HA does not forward it. -->
                <button type="button" appearance="plain" aria-expanded=${this.catalogModelsOpen}
                  @click=${() => { this.catalogModelsOpen = !this.catalogModelsOpen; }}>
                  ${this.catalogModelsOpen ? t.hideModels : t.showModels}
                </button>
                ${this.catalogModelsOpen ? html`<p class="model-aliases muted">${models.join(" · ")}</p>` : null}
              ` : null}`}
            <p class="muted">${subtitle}</p>
            <div class="supported-integrations muted">
              ${integrations.map((integration) => html`
                <span class=${integration}>${integration === "mqtt" ? "Zigbee2MQTT" : "ZHA"}</span>`)}
            </div>
            ${devicePath ? html`
              <a class="detail-link" href=${devicePath} @click=${this.followDetailLink}>${t.viewInHomeAssistant}&nbsp;<ha-icon icon="mdi:arrow-top-right" aria-hidden="true"></ha-icon></a>
            ` : device ? html`<p class="muted">${t.deviceUnavailable}</p>` : null}
            ${row?.matched_count ? html`<span class="supported-owned"><ha-icon icon="mdi:check" aria-hidden="true"></ha-icon> ${t.inHome}: ${row.matched_count}</span>` : null}
          </div>
        </ha-card>
        <div class="detail-groups">
          ${this.catalog?.local_preview ? html`
            <ha-alert class="preview-notice" alert-type="info">
              <strong>${t.previewMode}</strong><span>${t.previewDisabled}</span>
              ${this.catalog.developer ? staticHtml`
                <${action} type="button" appearance="plain" @click=${this.openCatalogSource}>
                  <span>${t.catalogSource}&nbsp;<ha-icon icon="mdi:arrow-top-right" aria-hidden="true"></ha-icon></span>
                </${action}>` : null}
            </ha-alert>` : null}
          ${this.detailLoading ? html`<p class="muted">${t.loading}</p>` : html`
            ${this.renderQuirkSection()}
            ${this.renderBlueprints()}
            ${this.renderDashboardCards()}
            ${empty && !this.announcement ? html`
              <p class="muted">${device ? t.noDeviceExtensions : t.noModelExtensions}</p>` : null}
          `}
        </div>
      </div>
    `;
  }

  /** Filter the loaded inventory without changing its order or requesting device details. */
  private renderDeviceList() {
    const t = this.text;
    const filters = this.deviceFilters;
    const integrations = [
      { value: "all", label: t.allIntegrations },
      { value: "zha", label: "ZHA" },
      { value: "mqtt", label: "Zigbee2MQTT" },
    ];
    const term = filters.query.trim().toLowerCase();
    const matches = this.devices.filter((item) =>
      (filters.integration === "all" || item.integration === filters.integration) &&
      [item.name, item.model ?? ""].some((text) => text.toLowerCase().includes(term)));
    // A device may independently have new extensions and installed updates.
    const updates = matches.filter((item) => item.update_available);
    const added = matches.filter((item) => item.new_extensions?.length);
    const rows = filters.status === "updates" ? updates : filters.status === "new" ? added : matches;
    const filtered = filters.query !== "" || filters.integration !== "all" || filters.status !== "all";
    const choices = [
      ["all", t.all, matches.length],
      ["updates", t.updates, updates.length],
      ["new", t.newFilter, added.length],
    ] as const;
    return staticHtml`
      <div class="device-nav">
        <h2>${t.devices}</h2>
        <${action} type="button" appearance="plain" @click=${() => this.navigateTo({ page: "supported" })}>
          <span>${t.supportedDevices}</span>
          <svg slot="end" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
            <path d="M8.6 16.6 13.2 12 8.6 7.4 10 6l6 6-6 6z"/>
          </svg>
        </${action}>
      </div>
      <div class="device-tools">
        <div class="device-filters" role="group" aria-label=${t.deviceFilters}>
          ${nativeTabs ? html`
            <ha-tab-group tab-only .active=${filters.status}
              @wa-tab-show=${(event: CustomEvent<{ name: DeviceFilters["status"] }>) => {
                // HA also announces the active tab on initial render.
                const status = event.detail.name;
                if (status !== this.deviceFilters.status) this.deviceFilters = { ...this.deviceFilters, status };
              }}>
              ${choices.map(([status, label, count]) => html`
                <ha-tab-group-tab slot="nav" panel=${status}>
                  ${label} <small class="variant-count">${count}</small>
                </ha-tab-group-tab>`)}
            </ha-tab-group>
          ` : choices.map(([status, label, count]) => html`
            <button type="button" aria-pressed=${filters.status === status}
              @click=${() => { this.deviceFilters = { ...filters, status }; }}>
              ${label} <small class="variant-count">${count}</small>
            </button>`)}
          <${action} class="clear-filters" type="button" size="s" appearance="plain"
            accessible-label=${t.clearFilters} aria-label=${t.clearFilters} title=${t.clearFilters} ?inert=${!filtered} @click=${() => {
              this.deviceFilters = DEFAULT_DEVICE_FILTERS;
              // Clear disappears, so move focus to All without opening a mobile keyboard.
              this.renderRoot.querySelector<HTMLElement>(".device-filters :is(ha-tab-group-tab, button):first-child")?.focus();
            }}>
            <ha-icon icon="mdi:filter-remove-outline" aria-hidden="true"></ha-icon><span>${t.clearFilters}</span>
          </${action}>
        </div>
        <div class="device-fields">
          ${staticHtml`
            <${deviceSearch} class="search" type="search" with-clear
              accessible-label=${t.deviceSearch} aria-label=${t.deviceSearch}
              .value=${filters.query} placeholder=${t.deviceSearch}
              @input=${(event: InputEvent) => {
                this.deviceFilters = { ...filters, query: (event.currentTarget as HTMLInputElement).value };
              }}></${deviceSearch}>`}
          ${nativeFields ? html`
            <ha-select aria-label=${t.integration} .options=${integrations} .value=${filters.integration}
              @selected=${(event: CustomEvent<{ value: DeviceFilters["integration"] }>) => {
                // HA reports the choice before the controlled value changes.
                this.deviceFilters = { ...filters, integration: event.detail.value };
              }}></ha-select>` : html`
            <select aria-label=${t.integration} @change=${(event: Event) => {
              const integration = (event.currentTarget as HTMLSelectElement).value as DeviceFilters["integration"];
              this.deviceFilters = { ...filters, integration };
            }}>
              ${integrations.map(({ value, label }) => html`
                <option .value=${value} .selected=${filters.integration === value}>${label}</option>`)}
            </select>`}
        </div>
      </div>
      ${rows.length ? html`<ul class="entries">${rows.map((item) => html`
        <li><button class="entry card" @click=${() => this.navigateTo({ page: "device", id: item.id }, item)}>
          ${this.renderProductImage(this.deviceImageIds.get(item.id))}
          <span class="entry-body">
            <b>${item.name}</b>
            <span class="muted">${item.model ?? t.unknown} · ${item.integration === "mqtt" ? "Zigbee2MQTT" : "ZHA"}</span>
            <span class="muted device-counts">
              <span>${countLabel(t, "extensionCount", item.compatible_count)}</span>
              ${item.new_extensions?.length ? html`<span class="new-count">${countLabel(t, "newCount", item.new_extensions.length)}</span>` : null}
              ${item.update_available ? html`<span class="update">${t.updateAvailable}</span>` : null}
            </span>
          </span>
          ${entryChevron}
        </button></li>`)}</ul>` : html`<p role="status">${!this.devices.length ? t.noDevices :
          !matches.length ? t.noFilterMatches : filters.status === "new" ? t.noNew : t.noUpdates}</p>`}
    `;
  }

  /** Show the selected list within the Hub route. */
  private renderList() {
    const t = this.text;
    const term = this.supportedQuery.trim().toLowerCase();
    const supported = this.homeSegment === "supported";
    const supportedRows = supported ? this.supportedDevices.filter((item) =>
      [...item.model, item.manufacturer].some((text) => text.toLowerCase().includes(term))) : [];
    const updates = supportedRows.filter((item) => item.update_available).length;
    return html`
      ${supported ? html`
        <div class="supported-tools">
          <p class="summary">${countLabel(t, "supportedSummary", supportedRows.length)}${updates ?
            html` · <span class="update">${countLabel(t, "updatesSummary", updates)}</span>` : null}</p>
          ${staticHtml`
            <${search} class="search" type="search" with-clear
              accessible-label=${t.modelSearch} aria-label=${t.modelSearch}
              .value=${this.supportedQuery} placeholder=${t.modelSearch}
              @input=${(event: InputEvent) => { this.supportedQuery = (event.currentTarget as HTMLInputElement).value; }}></${search}>`}
        </div>
        ${supportedRows.length ? html`<ul class="supported-grid">${supportedRows.map((item) => html`
          <li><button type="button" class="supported-product" @click=${() => this.navigateTo({ page: "model", id: item.id }, undefined, item)}>
            <span class="supported-art">
              ${item.matched_count ? html`<span class="supported-owned"><ha-icon icon="mdi:check" aria-hidden="true"></ha-icon> ${t.inHome}: ${item.matched_count}</span>` : null}
              ${this.renderProductImage(item.image_id)}
            </span>
            <span class="supported-title" title=${item.model.join(" / ")}>
              <b>${this.catalogLabel(item.model)}</b>
              ${item.model.length > 1 ? html`<span class="variant-count muted">+${item.model.length - 1}</span>` : null}
            </span>
            <span class="supported-integrations muted">
              ${item.integrations.map((integration) => html`
                <span class=${integration}>${integration === "mqtt" ? "Zigbee2MQTT" : "ZHA"}</span>`)}
            </span>
            <span class="supported-count muted">
              <span>${countLabel(t, "extensionCount", item.extension_count)}</span>
              ${item.update_available ? html`
                <span class="update" role="img" aria-label=${t.updateAvailable} title=${t.updateAvailable}>
                  <ha-icon icon="mdi:arrow-up-circle" aria-hidden="true">↑</ha-icon>
                </span>` : null}
              ${entryChevron}
            </span>
          </button></li>`)}</ul>` : html`<p>${term ? t.noSearch : t.noSupported}</p>`}
      ` : this.renderDeviceList()}
    `;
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

  /** Let HA handle focus and dismissal while the Hub tracks badge visibility. */
  private renderMenu() {
    const t = this.text;
    const items = [
      ...(this.catalog?.developer ? [{ id: "source", label: t.catalogSource, run: this.openCatalogSource }] : []),
      { id: "download", label: t.download, run: this.download },
      { id: "cards", label: t.installedCards, run: () => this.navigateTo({ page: "cards" }) },
    ];
    const dots = html`
      <svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
        <circle cx="12" cy="6" r="2"/><circle cx="12" cy="12" r="2"/><circle cx="12" cy="18" r="2"/>
      </svg>`;
    if (!nativeMenu) return html`
      <button type="button" class="menu-toggle" aria-label=${t.moreActions} aria-haspopup="menu"
        popovertarget="more-actions">${dots}</button>
      <div id="more-actions" popover="auto" role="menu"
        @toggle=${(event: ToggleEvent) => { this.menuOpen = event.newState === "open"; }}
        @keydown=${(event: KeyboardEvent) => {
          // The browser closes the popover but can drop focus inside a shadow root.
          if (event.key === "Escape") this.renderRoot.querySelector<HTMLElement>(".menu-toggle")?.focus();
        }}>
        ${items.map(item => html`<button role="menuitem" type="button" @click=${item.run}>${item.label}</button>`)}
      </div>`;

    // Both keyboard and pointer activation emit wa-select. Do not also handle item clicks.
    return staticHtml`
      <ha-dropdown placement="bottom-end" .open=${this.menuOpen}
        @wa-show=${() => { this.menuOpen = true; }}
        @wa-hide=${() => { this.menuOpen = false; }}
        @wa-select=${(event: CustomEvent<{ item: { value: string } }>) => {
          void items.find(item => item.id === event.detail.item.value)?.run();
        }}>
        <${icon} slot="trigger" class="menu-toggle" type="button" aria-haspopup="menu"
          label=${t.moreActions} aria-label=${t.moreActions}>${dots}</${icon}>
        ${items.map(item => html`<ha-dropdown-item value=${item.id}>${item.label}</ha-dropdown-item>`)}
      </ha-dropdown>`;
  }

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
      this.page === "catalog" ? this.catalogLabel() :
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
      <header class=${this.scrolled ? "scrolled" : ""}>
        ${back ? (officialBack ? html`
          <ha-icon-button-arrow-prev class="back-button" .disabled=${this.sourceBusy || this.backPending}
            .label=${backLabel} @click=${this.goBack}></ha-icon-button-arrow-prev>` : staticHtml`
          <${icon} class="back-button" type="button" ?disabled=${this.sourceBusy || this.backPending}
            label=${backLabel} aria-label=${backLabel} .path=${document.dir === "rtl" ? mdiArrowRight : mdiArrowLeft}
            @click=${this.goBack}>${toolbarIcon(document.dir === "rtl" ? mdiArrowRight : mdiArrowLeft)}</${icon}>`)
        : this.showSidebarToggle ? (officialSidebar ? html`
          <ha-menu-button class="sidebar-toggle"></ha-menu-button>` : staticHtml`
          <${icon} class="sidebar-toggle" type="button" label=${t.sidebarToggle} aria-label=${t.sidebarToggle}
            .path=${mdiMenu} @click=${this.toggleSidebar}>${toolbarIcon(mdiMenu)}</${icon}>`) : null}
        <h1 title=${headingTitle}>${heading}</h1>
        ${this.show === "ready" ? this.renderMenu() : null}
      </header>
      <div class="content" @scroll=${(event: Event) => {
        this.scrolled = (event.currentTarget as HTMLElement).scrollTop > 0;
        this.queueScrollWrite();
      }}><main>
        <div class="notice" role=${issue && customElements.get("ha-alert") ? nothing : "status"}>
          ${issue ? html`<ha-alert alert-type=${warning ? "warning" : "error"}>${t[issue]}</ha-alert>`
            : this.show !== "ready" ? t[this.show] : ""}
        </div>
        ${this.show === "error" ? staticHtml`<${action} appearance="outlined" @click=${this.load}><span>${t.retry}</span></${action}>` : null}
        ${this.show === "ready" && catalog ? html`
          ${this.page === "source" ? this.renderCatalogSource() : this.page === "cards" ? html`
            ${this.renderDashboardCards() ?? html`<p>${t.noCards}</p>`}
          ` : this.page === "detail" || this.page === "catalog" ? this.renderDetail()
            : this.renderList()}
          ${this.blueprints.some((item) => item.test_only) ? html`
            <footer class="catalog-foot">${t.synthetic}</footer>` : null}
        ` : null}
      </main></div>
    `;
  }
}

if (!customElements.get("sonoff-device-hub")) {
  customElements.define("sonoff-device-hub", DeviceHubPanel);
}
