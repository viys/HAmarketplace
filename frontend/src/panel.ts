import { LitElement, css, html, type PropertyValues } from "lit";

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
      line-height: 1.5;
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
    h1 { font-size: var(--ha-font-size-xl, 20px); line-height: 1.2; font-weight: var(--ha-font-weight-normal, 400); }
    h2 { font-size: clamp(1.05rem, 0.4vw + 1rem, 1.25rem); font-weight: 600; }
    h3 { font-size: clamp(1.1rem, 0.35vw + 1.05rem, 1.25rem); font-weight: 600; margin: 1.35rem 0 0.55rem; }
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
      min-height: var(--header-height, 56px);
      padding-inline: 24px 12px;
      color: var(--app-header-text-color, var(--hub-ink));
      background: var(--hub-bar);
      border-bottom: var(--app-header-border-bottom, 1px solid var(--hub-edge));
    }
    header.scrolled { box-shadow: var(--hub-strip), var(--ha-box-shadow-s, 0 2px 4px #0003); }
    header:has(.sidebar-toggle, .back-button) { padding-inline-start: 4px; }
    .actions { display: flex; flex-wrap: wrap; gap: 0.55rem 1rem; }
    header h1 { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .actions { align-items: center; }
    .muted, .summary { color: var(--hub-secondary); }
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
    .menu { position: relative; margin-inline-start: auto; }
    .menu-toggle, .sidebar-toggle, .back-button {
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
    :is(.menu-toggle, .sidebar-toggle, .back-button) svg { width: 24px; height: 24px; }
    :is(.menu-toggle, .sidebar-toggle, .back-button):hover:not(:disabled) { background: color-mix(in srgb, currentColor 8%, transparent); }
    .menu-panel {
      position: absolute;
      inset-inline-end: 0;
      top: calc(100% + 0.25rem);
      z-index: 2;
      min-width: 12.5rem;
      padding: 0.35rem;
      border: 1px solid var(--hub-edge);
      border-radius: 0.55rem;
      color: var(--hub-ink);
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

    button, input, .device-tools select {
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
    button:focus-visible, input:focus-visible, .device-tools select:focus-visible {
      outline: 2px solid var(--hub-accent);
      outline-offset: 2px;
    }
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
      grid-template-columns: repeat(2, minmax(0, 1fr));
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
    .catalog-source input[type="file"] { width: 100%; min-height: 2.75rem; }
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
    .search input, .device-tools select {
      width: 100%;
      min-height: 2.65rem;
      border: 1px solid var(--hub-edge);
      background: var(--hub-surface);
      padding: 0.4rem 0.75rem;
    }
    main:has(.device-tools) { container-type: inline-size; }
    .device-tools, .device-filters, .device-fields {
      display: flex;
      align-items: center;
      gap: 0.65rem;
      flex-wrap: wrap;
    }
    .device-tools { justify-content: space-between; margin-block: 0 1rem; }
    .device-fields { flex: 1 1 21rem; max-width: 28rem; }
    .device-fields .search { flex: 1 1 10rem; min-width: 0; margin: 0; }
    .integration-select { position: relative; max-width: 100%; }
    .integration-select select { appearance: none; padding-inline-end: 2.25rem; cursor: pointer; }
    .integration-select::after {
      content: "";
      position: absolute;
      inset-inline-end: 0.9rem;
      top: 50%;
      width: 0.38rem;
      height: 0.38rem;
      border: solid currentColor;
      border-width: 0 2px 2px 0;
      transform: translateY(-70%) rotate(45deg);
      pointer-events: none;
    }
    .device-filters { gap: 0.3rem; }
    .device-filters button {
      display: inline-flex;
      align-items: center;
      gap: 0.45rem;
      font-size: 0.95rem;
      font-weight: 550;
      color: var(--hub-secondary);
      background: transparent;
      border-color: transparent;
    }
    .device-filters button[aria-pressed="true"] {
      color: color-mix(in srgb, var(--hub-accent) 63%, var(--hub-ink));
      background: color-mix(in srgb, var(--hub-accent) 12%, var(--hub-surface));
    }
    .device-filters span {
      padding-inline: 0.4rem;
      border-radius: 1rem;
      background: color-mix(in srgb, currentColor 10%, transparent);
      font-size: 0.85rem;
      font-variant-numeric: tabular-nums;
    }
    .device-filters .link { margin-inline-start: 0.4rem; color: var(--hub-accent); }
    .device-filters .link:hover { text-decoration: underline; }
    @container (max-width: 48rem) {
      .device-tools { flex-direction: column-reverse; align-items: stretch; gap: 0.45rem; }
      .device-fields { flex: auto; max-width: none; }
      .device-filters button { padding-inline: 0.55rem; }
      .device-filters .link { margin-inline-start: auto; }
    }
    @container (max-width: 27rem) {
      .device-filters button { gap: 0.3rem; padding-inline: 0.45rem; }
      .device-filters .link { padding-inline: 0; }
    }
    @container (max-width: 22rem) {
      .integration-select { width: 100%; }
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
    .card-description {
      margin: 0.35rem 0 0;
      color: var(--hub-secondary);
      white-space: normal;
      overflow-wrap: anywhere;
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
    .new-count, .new-badge {
      color: color-mix(in srgb, var(--success-color, #159673) 60%, var(--hub-ink));
      font-weight: 600;
      white-space: nowrap;
    }
    .new-badge {
      display: inline-block;
      margin-inline-start: 0.5rem;
      padding: 0.08rem 0.4rem;
      border-radius: 0.35rem;
      background: color-mix(in srgb, var(--success-color, #159673) 13%, var(--hub-surface));
      vertical-align: middle;
      font-size: 0.75rem;
      letter-spacing: 0.03em;
    }
    .fixture { font-size: 0.85rem; color: var(--hub-secondary); margin-top: 0.25rem; }
    .card .actions {
      margin-top: 0.65rem;
      width: 100%;
      justify-content: flex-end;
      flex: 1 1 auto;
    }
    .card .actions button { white-space: nowrap; flex: 0 0 auto; }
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
    .entry-body { overflow-wrap: anywhere; }
    .entry-body .device-counts { display: flex; flex-wrap: wrap; column-gap: 0.8rem; }
    .device-counts > span { position: relative; }
    /* The row clips the separator at the start of each wrapped line. */
    .device-counts > span + span::before {
      content: "·";
      position: absolute;
      inset-inline-start: -0.8rem;
      width: 0.8rem;
      text-align: center;
      color: var(--hub-secondary);
      font-weight: 400;
    }

    /* Size the grid and both detail views to the room left by the HA sidebar. */
    main:has(.supported-tools, .detail-layout) {
      max-width: 70rem;
      padding-inline: clamp(0.85rem, 3%, 2.5rem);
      container-type: inline-size;
    }
    .supported-tools {
      display: flex;
      align-items: center;
      justify-content: space-between;
      flex-wrap: wrap;
      gap: 0.75rem;
      margin-block: 0 1rem;
    }
    .supported-tools .summary, .supported-tools .search { margin: 0; }
    .supported-tools .search { width: min(100%, 20rem); }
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
      border-radius: 0.9rem;
      overflow-wrap: anywhere;
      gap: 0.35rem;
    }
    .supported-product:hover, .supported-product:focus-visible {
      box-shadow: 0 3px 12px color-mix(in srgb, var(--hub-accent) 12%, transparent);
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
      font-size: 0.8rem;
      font-weight: 600;
      color: color-mix(in srgb, var(--success-color, #28a584) 70%, var(--hub-ink));
    }
    .supported-title {
      display: flex;
      align-items: center;
      gap: 0.45rem;
      min-width: 0;
    }
    .supported-product b {
      font-size: 1.05rem;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }
    .variant-count {
      flex: none;
      padding: 0.1rem 0.4rem;
      border-radius: 1rem;
      background: color-mix(in srgb, var(--hub-ink) 9%, transparent);
      font-size: 0.78rem;
      font-weight: 500;
    }
    .supported-integrations, .supported-count {
      display: flex;
      align-items: center;
      flex-wrap: wrap;
      gap: 0.25rem 0.8rem;
      font-size: 0.85rem;
    }
    .supported-integrations { margin-bottom: 0.5rem; }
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
      margin-top: auto;
      padding-top: 0.65rem;
      border-top: 1px solid var(--hub-edge);
      justify-content: space-between;
    }
    .supported-count .update { font-weight: 600; }
    @container (max-width: 41rem) {
      .supported-tools .search { width: 100%; }
      .supported-grid {
        grid-template-columns: repeat(2, minmax(0, 1fr));
        gap: 0.65rem;
      }
      .supported-product { padding: 0.75rem; }
      .supported-product b { font-size: 0.95rem; }
      .supported-art { min-height: 6rem; }
      .supported-art .product-image { width: 4.5rem; }
      .supported-integrations, .supported-count { font-size: 0.8rem; column-gap: 0.55rem; }
      .supported-integrations span::before { display: none; }
    }
    @container (max-width: 18rem) {
      .supported-grid { grid-template-columns: minmax(0, 1fr); }
    }
    .device-nav {
      display: flex;
      align-items: center;
      justify-content: space-between;
      flex-wrap: wrap;
      gap: 0.5rem;
      margin-bottom: 0.75rem;
    }
    .device-nav button.link {
      display: inline-flex;
      align-items: center;
      gap: 4px;
      font-size: 14px;
      font-weight: 500;
      min-height: 44px;
    }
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
        justify-content: flex-end;
      }
      .entries {
        display: grid;
        gap: 0.55rem;
      }
      .entries li { margin: 0; }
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
      border: 1px solid var(--hub-edge);
      border-radius: 0.9rem;
      background: var(--hub-surface);
    }
    .device-hero .product-image { width: 100%; }
    .device-hero p { margin-top: 0.25rem; }
    .device-hero .supported-title { margin: 0; }
    .device-hero h2 { min-width: 0; overflow-wrap: anywhere; }
    .device-hero .model-toggle {
      display: inline-block;
      margin-top: 0.15rem;
      min-height: 2rem;
      font-size: 0.86rem;
      font-weight: 500;
    }
    .device-hero .model-aliases { margin-top: 0.15rem; }
    .device-hero .supported-integrations { margin: 0.45rem 0 0; }
    .device-hero .supported-integrations span::before { display: inline-block; }
    .device-hero .supported-owned { display: block; margin-top: 0.55rem; }
    .device-hero .detail-link { display: inline-block; padding-block: 0.45rem; font-size: 0.9rem; }
    .detail-groups h3 {
      display: flex;
      align-items: baseline;
      flex-wrap: wrap;
      gap: 0.1rem 0.55rem;
      margin: 0 0 0.65rem;
      font-size: 1.125rem;
    }
    .detail-groups h3 small { color: var(--hub-secondary); font-size: 0.8rem; font-weight: 400; }
    .detail-groups .entries { gap: 0; }
    .preview-notice {
      display: flex;
      align-items: center;
      flex-wrap: wrap;
      gap: 0.25rem 1rem;
      padding: 0.75rem 1rem;
      background: var(--detail-tint);
      border-radius: 0.85rem;
      font-size: 0.9rem;
      line-height: 1.45;
    }
    .preview-notice strong { display: block; color: var(--detail-accent); font-size: 1rem; }
    .preview-notice button.link { font-size: inherit; color: var(--detail-accent); }
    .preview-notice button.link:hover { text-decoration: underline; }
    .status-unavailable { color: color-mix(in srgb, var(--warning-color, #f90) 48%, var(--hub-ink)); }
    .blueprint-guide { margin: -0.35rem 0 0.75rem; font-size: 0.9rem; color: var(--hub-secondary); }
    .detail-link {
      color: var(--detail-accent);
      text-decoration-color: color-mix(in srgb, currentColor 45%, transparent);
      text-underline-offset: 0.18em;
    }
    .detail-link:hover { text-decoration-color: currentColor; }
    .detail-link:focus-visible { outline: 2px solid var(--hub-accent); outline-offset: 2px; }
    .remove-action { margin-inline-start: auto; color: var(--hub-secondary); font-weight: 550; }
    .remove-action:is(:hover, :focus):not(:disabled) {
      color: color-mix(in srgb, var(--error-color, #db3636) 82%, var(--hub-ink));
      border-color: currentColor;
      outline-color: currentColor;
      background: color-mix(in srgb, currentColor 8%, transparent);
    }
    .detail-groups .card {
      display: grid;
      grid-template-columns: auto minmax(0, 1fr);
      align-items: start;
      gap: 0.7rem;
      margin: 0;
      padding: 1rem;
      border-radius: 0;
    }
    .detail-groups .card:first-of-type { border-radius: 0.85rem 0.85rem 0 0; }
    .detail-groups .card:last-of-type { border-end-start-radius: 0.85rem; border-end-end-radius: 0.85rem; }
    .detail-groups .card + .card { margin-top: 0; border-top: 0; }
    .detail-groups .card b { font-size: 1rem; font-weight: 600; line-height: 1.35; text-wrap: balance; }
    .detail-groups .card-meta { color: var(--hub-secondary); font-size: 0.85rem; gap: 0.25rem 0.65rem; }
    .detail-groups .card p { margin-top: 0.45rem; }
    .detail-groups .card a { white-space: normal; }
    .detail-groups .problem { color: var(--error-color, var(--hub-ink)); }
    .detail-groups .installed { color: color-mix(in srgb, var(--success-color, #28a584) 58%, var(--hub-ink)); }
    .detail-groups .update { color: var(--detail-accent); font-weight: 600; }
    .detail-icon {
      width: 1.3rem;
      height: 1.3rem;
      padding: 0.55rem;
      border-radius: 0.65rem;
      color: var(--hub-accent);
      background: var(--detail-tint);
      stroke: currentColor;
      fill: none;
      stroke-width: 1.8;
      stroke-linejoin: round;
      stroke-linecap: round;
    }
    .detail-groups .card .actions {
      grid-column: 2;
      justify-content: flex-start;
      gap: 0.5rem;
      margin: 0;
    }
    .detail-groups .actions:not(:has(button)) { display: none; }
    .detail-groups .card .actions button { white-space: normal; max-width: 100%; font-weight: 550; }
    .detail-groups .card:not(:has(.restart-notice)) .actions:has(> .remove-action:only-child) {
      grid-column: 3;
      grid-row: 1;
      align-self: center;
      width: auto;
    }
    .detail-groups button.primary:not(:disabled) {
      color: var(--detail-accent);
      background: var(--detail-tint);
      border-color: transparent;
    }
    .detail-groups .card:has(.update) button.primary:not(:disabled) {
      color: var(--hub-surface);
      background: var(--detail-accent);
    }
    .detail-groups .card button.primary:hover:not(:disabled) { border-color: var(--hub-accent); }
    .restart-notice {
      display: flex;
      gap: 0.4rem;
      color: var(--detail-accent);
      font-size: 0.875rem;
      line-height: 1.45;
    }
    .restart-notice svg { flex: none; width: 1.15em; height: 1.15em; margin-top: 0.15em; }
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

    @media (max-width: 30rem) {
      .catalog-foot { font-size: 0.85rem; }
    }

    @media (prefers-reduced-motion: reduce) { * { scroll-behavior: auto; } }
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
    this.sourceFakeIp = this.sourceSavedFakeIp = false;
    this.sourceUrl = this.sourceSavedUrl = this.sourceText = this.sourceSavedText = "";
    this.sourceInstall = this.sourceSavedInstall = this.sourceBusy = this.sourceSaving = false;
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

  /** Close the menu on a press anywhere outside it, including the HA sidebar. */
  private readonly onOutsidePress = (event: PointerEvent) => {
    const menu = this.menuOpen && this.renderRoot.querySelector(".menu");
    if (menu && !event.composedPath().includes(menu)) this.menuOpen = false;
  };

  /** Close the menu with Escape and return focus to its button. */
  private readonly onMenuKey = (event: KeyboardEvent) => {
    if (event.key !== "Escape" || !this.menuOpen) return;
    this.menuOpen = false;
    this.renderRoot.querySelector<HTMLButtonElement>(".menu-toggle")?.focus();
  };

  /** Resume listening when HA reattaches the panel. */
  connectedCallback() {
    super.connectedCallback();
    // Capture the press before another element can stop it.
    window.addEventListener("pointerdown", this.onOutsidePress, true);
    window.addEventListener("keydown", this.onMenuKey);
    this.hubRouteShown = hubRouteShown();
    window.addEventListener("location-changed", this.onLocation);
    window.addEventListener("popstate", this.onPopState);
    document.addEventListener("visibilitychange", this.observeNewBadges);
    this.syncConnection();
  }

  /** Remove HA listeners and invalidate outstanding work. */
  disconnectedCallback() {
    window.removeEventListener("pointerdown", this.onOutsidePress, true);
    window.removeEventListener("keydown", this.onMenuKey);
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
      let catalog = await call(hass, "get_catalog_status", isCatalog);
      for (let count = 0; catalog.outcome === "refreshing" && count < 44; count += 1) {
        await new Promise((resolve) => setTimeout(resolve, 500));
        if (sequence !== this.sequence) return;
        catalog = await call(hass, "get_catalog_status", isCatalog);
      }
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
    if (this.page === "source") this.discardPreview();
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
        mode: SourceMode; developer?: boolean; allow_install: boolean;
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
      this.sourceInstall = this.sourceSavedInstall = source.allow_install;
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
    const generation = ++this.previewGeneration;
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
      this.sourceSavedInstall = this.sourceInstall;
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
    if (saved === "bundled" || saved === "package") {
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
    const sameSource = this.sourceMode === catalog?.source_mode;
    const packageActive = sameSource && this.sourceMode === "package";
    const savedMode = catalog?.source_mode;
    const sourceDirty = !!preview || !sameSource;
    const reusePackage = this.sourceMode === "package" && !preview && !packageActive && !!catalog?.package_digest;
    const saveLabel = this.sourceMode === "package" ? (preview ? t.packageConfirm : t.sourceUsePackage)
      : t.sourceUseBundled;
    return html`
      <form class="catalog-source" @submit=${this.saveCatalogSource}>
        <fieldset ?disabled=${this.sourceBusy}>
          <legend>${t.catalogSource}</legend>
          <div class="source-choices">
            ${(["bundled", "package"] as const).map((mode) => html`
              <label><input type="radio" name="catalog-source" .value=${mode}
                .checked=${this.sourceMode === mode} @change=${() => {
                  this.discardPreview();
                  this.sourceMode = mode;
                  this.announcement = undefined;
                }}>${{ bundled: t.sourceBundled, package: t.sourcePackage }[mode]}</label>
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
            <p>${formatLabel(t.packagePreviewCounts, preview)}</p>
            <p>${t.packageWarning}</p>
          </div>` : null}` : null}
        ${(sourceDirty || this.sourceSaving) && (this.sourceMode !== "package" || preview || reusePackage || this.sourceSaving || savedMode === "package") ? html`
          <div class="actions">
            <button type="submit" class="primary ${this.sourceSaving ? "is-saving" : ""}" ?disabled=${this.sourceBusy}>${this.sourceSaving ? t.sourceSaving : saveLabel}</button>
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
          <svg class="detail-icon" viewBox="0 0 24 24" aria-hidden="true">
            <rect x="3" y="3" width="18" height="18" rx="2"/>
            <path d="M3 9h18M10 9v12"/>
          </svg>` : null}
        <div>
          <b>${card.title}${card.installable === false ? null : this.renderNewBadge("dashboard_card", card.id)}</b>
          ${card.description ? html`<p class="card-description">${card.description}</p>` : null}
          <div class="card-meta">
            ${detail && card.state === "installed" ? html`<span class="installed">✓ ${t.quirkInstalled}</span>` : null}
            ${detail && card.state === "available" && card.installable === false ? html`<span>${t.notAvailable}</span>` : null}
            ${detail && card.update_available ? html`<span class="update">↑ ${t.updateAvailable}</span>` : null}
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
          ${card.state === "yaml_pending" ? html`
            <button @click=${() => this.loadDashboardCards()}>
              ${t.retry}
            </button>` : null}
          ${detail && card.state === "available"
            && card.installable !== false && !this.catalog?.local_preview ? html`
            <button class="primary" ?disabled=${this.cardBusy} @click=${() => this.changeDashboardCard(card, false)}>
              ${t.quirkInstall}
            </button>` : null}
          ${detail && this.canUpdateCard(card) && card.installable !== false && !this.catalog?.local_preview ? html`
            <button class="primary" ?disabled=${this.cardBusy} @click=${() => this.changeDashboardCard(card, false)}>
              ${t.quirkUpdate}
            </button>` : null}
          ${card.owned && card.state !== "yaml_pending" ? html`
            <button type="button" class="remove-action" ?disabled=${this.cardBusy} @click=${() => this.changeDashboardCard(card, true)}>
              ${t.quirkRemove}
            </button>` : null}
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
            <svg class="detail-icon" viewBox="0 0 24 24" aria-hidden="true">
              <path d="M12 8V4 M4 15v-1a6 6 0 0 1 6-6h4a6 6 0 0 1 6 6v1
                       h2v3h-2v2a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1v-2H2v-3Z"/>
              <g fill="currentColor" stroke="none">
                <circle cx="12" cy="4" r="2"/>
                <circle cx="8.5" cy="15.5" r="2"/>
                <circle cx="15.5" cy="15.5" r="2"/>
              </g>
            </svg>
            <div>
              <b>${link && !this.blueprintBusy ? html`
                <a class="detail-link" href=${link} @click=${this.followDetailLink}>${item.name}<span aria-hidden="true">&nbsp;↗</span></a>` : item.name}${status ? this.renderNewBadge("blueprint", item.id) : null}</b>
              <div class="card-meta">
                ${platforms?.length ? html`<span class="muted">${platforms.map((p) => p === "mqtt" ? "Z2M" : "ZHA").join(" · ")}</span>` : null}
                ${missing ? html`<span role="status" class=${status === null ? "" : "status-unavailable"}>
                  ${status === null ? t.blueprintChecking : t.blueprintUnavailable}
                </span>` : imported ? html`<span class="installed">✓ ${t.installed}</span>` : t.blueprintNotImported}
                ${link && !status?.path?.trim() ? html`<span>${t.blueprintSearch} ${item.id}.yaml</span>` : null}
                ${status?.update_available ? html`<span class="update">↑ ${t.updateAvailable}</span>` : null}
                ${versions ? html`<span>${versions}</span>` : null}
              </div>
              ${item.test_only ? html`<div class="fixture">${t.synthetic}</div>` : null}
            </div>
            <div class="actions">
              ${missing ? html`
                <button type="button" ?disabled=${status === null}
                  @click=${() => this.loadBlueprintStatuses([item])}>${t.retry}</button>` : null}
              ${!imported && canOpenOfficial ? html`
                <button class="primary" ?disabled=${this.blueprintBusy}
                  @click=${() => this.openOfficialImport(item.id)}>${t.import}</button>` : null}
              ${imported && status?.update_available && canOpenOfficial ? html`
                <button class="primary" ?disabled=${this.blueprintBusy}
                  @click=${() => this.openOfficialImport(item.id)}>${t.blueprintReimport}</button>` : null}
              ${imported && !item.test_only ? html`
                <button type="button" class="remove-action" ?disabled=${this.blueprintBusy}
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
          <svg class="detail-icon" viewBox="0 0 24 24" aria-hidden="true">
            <path d="M3 7a1 1 0 0 1 1-1h4v-.5a2.5 2.5 0 0 1 5 0V6h4
                     a1 1 0 0 1 1 1v4h.5a2.5 2.5 0 0 1 0 5H18v4
                     a1 1 0 0 1-1 1h-3a3.5 3.5 0 0 0-7 0H4
                     a1 1 0 0 1-1-1v-3a3.5 3.5 0 0 0 0-7Z"/>
          </svg>
          <div>
            <b>${this.device?.model ?? this.catalogLabel() ?? item.device_model}${this.renderNewBadge("zha_quirk", item.extension_id)}</b>
            <div class="card-meta">
              ${present ? html`<span class="installed">✓ ${t.quirkInstalled}</span>` : t.quirkNotInstalled}
              ${item.update_available ? html`<span class="update">↑ ${t.updateAvailable}</span>` : null}
              ${versions ? html`<span>${versions}</span>` : null}
            </div>
            ${!item.zha_configured ? html`<p role="status" class="notice">${t.quirkRequiresZha}</p>` : null}
            ${message ? html`<p role="status" class=${this.quirkError ? "notice problem" : "notice"}>${message}</p>` : null}
            ${this.quirkRestart ? html`
              <p class="restart-notice" role="status">
                <svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2">
                  <circle cx="12" cy="12" r="9"/><path stroke-linecap="round" d="M12 11v5M12 7.5v.1"/>
                </svg>
                ${t.quirkApplyRestart}
              </p>` : null}
          </div>
          <div class="actions">
            ${canStage && !present && !this.catalog?.local_preview ?
              html`<button class="primary" ?disabled=${writeDisabled}
                @click=${() => this.changeQuirk("install")}>${t.quirkInstall}</button>` : null}
            ${canStage && present && item.update_available && !this.catalog?.local_preview ?
              html`<button class="primary" ?disabled=${writeDisabled}
                @click=${() => this.changeQuirk("update")}>${t.quirkUpdate}</button>` : null}
            ${canStage && present ?
              html`<button type="button" class="remove-action" ?disabled=${this.quirkWorking}
                @click=${() => this.changeQuirk("remove")}>${t.quirkRemove}</button>` : null}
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
        <aside class="device-hero">
          ${this.renderProductImage(imageId)}
          <div>
            ${device ? html`<h2>${title}</h2>` : html`
              <div class="supported-title" title=${models?.join(" / ") ?? ""}>
                <h2>${title}</h2>
                ${models && models.length > 1 ? html`<span class="variant-count muted">+${models.length - 1}</span>` : null}
              </div>
              ${models && models.length > 1 ? html`
                <button type="button" class="link model-toggle"
                  aria-expanded=${this.catalogModelsOpen ? "true" : "false"}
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
              <a class="detail-link" href=${devicePath} @click=${this.followDetailLink}>${t.viewInHomeAssistant}<span aria-hidden="true">&nbsp;↗</span></a>
            ` : device ? html`<p class="muted">${t.deviceUnavailable}</p>` : null}
            ${row?.matched_count ? html`<span class="supported-owned">✓ ${t.inHome}: ${row.matched_count}</span>` : null}
          </div>
        </aside>
        <div class="detail-groups">
          ${this.catalog?.local_preview ? html`
            <div class="preview-notice">
              <div><strong>${t.previewMode}</strong><span>${t.previewDisabled}</span></div>
              ${this.catalog.developer ? html`
                <button type="button" class="link" @click=${this.openCatalogSource}>
                  ${t.catalogSource}<span aria-hidden="true">&nbsp;↗</span>
                </button>` : null}
            </div>` : null}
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
    const term = filters.query.trim().toLowerCase();
    const matches = this.devices.filter((item) =>
      (filters.integration === "all" || item.integration === filters.integration) &&
      [item.name, item.model ?? ""].some((text) => text.toLowerCase().includes(term)));
    // A device may independently have new extensions and installed updates.
    const updates = matches.filter((item) => item.update_available);
    const added = matches.filter((item) => item.new_extensions?.length);
    const rows = filters.status === "updates" ? updates : filters.status === "new" ? added : matches;
    const filtered = filters.query !== "" || filters.integration !== "all" || filters.status !== "all";
    return html`
      <div class="device-nav">
        <h2>${t.devices}</h2>
        <button type="button" class="link" @click=${() => this.navigateTo({ page: "supported" })}>
          ${t.supportedDevices}
          <svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
            <path d="M8.6 16.6 13.2 12 8.6 7.4 10 6l6 6-6 6z"/>
          </svg>
        </button>
      </div>
      <div class="device-tools">
        <div class="device-filters" role="group" aria-label=${t.deviceFilters}>
          <button type="button" aria-pressed=${filters.status === "all"}
            @click=${() => { this.deviceFilters = { ...filters, status: "all" }; }}>
            ${t.all} <span>${matches.length}</span>
          </button>
          <button type="button" aria-pressed=${filters.status === "updates"}
            @click=${() => { this.deviceFilters = { ...filters, status: "updates" }; }}>
            ${t.updates} <span>${updates.length}</span>
          </button>
          <button type="button" aria-pressed=${filters.status === "new"}
            @click=${() => { this.deviceFilters = { ...filters, status: "new" }; }}>
            ${t.newFilter} <span>${added.length}</span>
          </button>
          ${filtered ? html`<button type="button" class="link" @click=${() => {
            this.deviceFilters = DEFAULT_DEVICE_FILTERS;
            // The clear button disappears. Keep focus in the group without opening a mobile keyboard.
            this.renderRoot.querySelector<HTMLButtonElement>(".device-filters button")?.focus();
          }}>${t.clearFilters}</button>` : null}
        </div>
        <div class="device-fields">
          <div class="search">
            <label class="sr-only" for="query">${t.deviceSearch}</label>
            <input id="query" type="search" .value=${filters.query} placeholder=${t.deviceSearch}
              @input=${(event: InputEvent) => {
                this.deviceFilters = { ...filters, query: (event.target as HTMLInputElement).value };
              }}>
          </div>
          <div class="integration-select">
            <select aria-label=${t.integration} .value=${filters.integration} @change=${(event: Event) => {
              const integration = (event.target as HTMLSelectElement).value as DeviceFilters["integration"];
              this.deviceFilters = { ...filters, integration };
            }}>
              <option value="all">${t.allIntegrations}</option>
              <option value="zha">ZHA</option>
              <option value="mqtt">Zigbee2MQTT</option>
            </select>
          </div>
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
          <span class="entry-chevron" aria-hidden="true">›</span>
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
          <div class="search">
            <label class="sr-only" for="query">${t.modelSearch}</label>
            <input id="query" type="search" .value=${this.supportedQuery} placeholder=${t.modelSearch}
              @input=${(event: InputEvent) => { this.supportedQuery = (event.target as HTMLInputElement).value; }}>
          </div>
        </div>
        ${supportedRows.length ? html`<ul class="supported-grid">${supportedRows.map((item) => html`
          <li><button type="button" class="supported-product" @click=${() => this.navigateTo({ page: "model", id: item.id }, undefined, item)}>
            <span class="supported-art">
              ${item.matched_count ? html`<span class="supported-owned">✓ ${t.inHome}: ${item.matched_count}</span>` : null}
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
              ${item.update_available ? html`<span class="update">↑ ${t.updateAvailable}</span>` :
                html`<span class="entry-chevron" aria-hidden="true">›</span>`}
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
    const heading = title ?? t.title;
    const headingTitle = this.page === "catalog" ? this.catalogModels()?.join(" / ") ?? heading : heading;
    return html`
      <header class=${this.scrolled ? "scrolled" : ""}>
        ${back ? html`
          <button class="back-button" type="button" ?disabled=${this.sourceBusy || this.backPending}
            aria-label=${parent.page === "supported" ? t.backToSupported :
              parent.page === "home" ? t.backToDevices : t.backToPrevious}
            @click=${this.goBack}>
            <svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
              <path d="M20 11H7.83l5.59-5.59L12 4l-8 8 8 8 1.42-1.41L7.83 13H20z"/>
            </svg>
          </button>` : this.showSidebarToggle ? html`
          <button class="sidebar-toggle" type="button" aria-label=${t.sidebarToggle} @click=${this.toggleSidebar}>
            <svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
              <path d="M3 6h18v2H3zm0 5h18v2H3zm0 5h18v2H3z"/>
            </svg>
          </button>` : null}
        <h1 title=${headingTitle}>${heading}</h1>
        ${this.show === "ready" ? html`
          <div class="menu">
            <button class="menu-toggle" type="button" aria-haspopup="menu"
              aria-expanded=${this.menuOpen ? "true" : "false"}
              aria-label=${t.moreActions}
              @click=${() => { this.menuOpen = !this.menuOpen; }}>
              <svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
                <circle cx="12" cy="6" r="2"/><circle cx="12" cy="12" r="2"/><circle cx="12" cy="18" r="2"/>
              </svg>
            </button>
            ${this.menuOpen ? html`
              <div class="menu-panel" role="menu">
                ${this.catalog?.developer ? html`<button role="menuitem" type="button" @click=${this.openCatalogSource}>${t.catalogSource}</button>` : null}
                <button role="menuitem" type="button" @click=${this.download}>${t.download}</button>
                <button role="menuitem" type="button" @click=${() => this.navigateTo({ page: "cards" })}>${t.installedCards}</button>
              </div>
            ` : null}
          </div>
        ` : null}
      </header>
      <div class="content" @scroll=${(event: Event) => {
        this.scrolled = (event.currentTarget as HTMLElement).scrollTop > 0;
        this.queueScrollWrite();
      }}><main>
        <div role="status" class="notice">
          ${this.show !== "ready" ? t[this.show] : this.announcement ? t[this.announcement] : ""}
        </div>
        ${this.show === "error" ? html`<button @click=${this.load}>${t.retry}</button>` : null}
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
