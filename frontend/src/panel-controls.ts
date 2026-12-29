/** Shared Home Assistant control fallbacks and Hub chrome helpers. */
import { LitElement, html } from "lit";
import { html as staticHtml, literal } from "lit/static-html.js";

import type { DeviceFilters } from "./hub-route";

// Pick registered elements once so late HA imports cannot replace a focused control.
export const nativeTabs = Boolean(customElements.get("ha-tab-group") && customElements.get("ha-tab-group-tab"));
export const action = customElements.get("ha-button") ? literal`ha-button` : literal`button`;
export const icon = customElements.get("ha-icon-button") ? literal`ha-icon-button` : literal`button`;
export const nativeMenu = Boolean(customElements.get("ha-dropdown") && customElements.get("ha-dropdown-item"));
export const search = customElements.get("ha-input") ? literal`ha-input` : literal`input`;

// Use a matching pair on the device list, including on older HA versions.
export const nativeFields = Boolean(customElements.get("ha-input") && customElements.get("ha-select"));
export const deviceSearch = nativeFields ? search : literal`input`;

export const entryChevron = html`
  <svg class="entry-chevron" viewBox="0 0 12 20" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
    <path d="m4 5 5 5-5 5"/>
  </svg>`;

// Official HA toolbar icons. Fall back to these paths when the wrapper elements are missing.
export const mdiArrowLeft = "M20,11V13H8L13.5,18.5L12.08,19.92L4.16,12L12.08,4.08L13.5,5.5L8,11H20Z";
export const mdiArrowRight = "M4,11V13H16L10.5,18.5L11.92,19.92L19.84,12L11.92,4.08L10.5,5.5L16,11H4Z";
export const mdiMenu = "M3,6H21V8H3V6M3,11H21V13H3V11M3,16H21V18H3V16Z";
export const officialBack = Boolean(customElements.get("ha-icon-button-arrow-prev"));
export const officialSidebar = Boolean(customElements.get("ha-menu-button"));
export const toolbarIcon = (path: string) => customElements.get("ha-icon-button")
  ? null
  : html`<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d=${path}/></svg>`;

export const DEFAULT_DEVICE_FILTERS: DeviceFilters = { query: "", integration: "all", status: "all" };

export type Page = "list" | "detail" | "cards" | "catalog" | "source";
export type SourceMode = "bundled" | "package";
export type PackagePreview = {
  token: string; digest: string; built_at?: string; blueprints: number; quirks: number; dashboard: number;
};
export type Show = "loading" | "ready" | "reconnecting" | "error";
export type { DeviceFilters };

/** Keep child markup in the panel shadow tree so existing styles still apply. */
export class HubLightElement extends LitElement {
  protected createRenderRoot() {
    return this;
  }
}

/** Bubble inside the panel shadow tree without crossing into the document. */
export function emitHubEvent(target: EventTarget, name: string, detail?: unknown) {
  target.dispatchEvent(new CustomEvent(name, { detail, bubbles: true }));
}

/** Keep a fixed slot and the same decorative fallback in every device view. */
export function renderProductImage(id: string | undefined, url: string | undefined) {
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

/** Format installed/available SemVer for list and detail rows. */
export function formatVersions(
  installed: string | null | undefined, available: string | null | undefined, update: boolean, cards = false,
) {
  if (update && installed && available) return `${installed} ${cards ? "->" : "→"} ${available}`;
  return installed ?? available ?? null;
}

/** Prefer the Supported search hit, otherwise the first catalog model. */
export function catalogLabel(models: string[] | undefined, supportedQuery: string) {
  if (!models?.length) return undefined;
  const term = supportedQuery.trim().toLowerCase();
  return (term && models.find((model) => model.toLowerCase().includes(term))) || models[0];
}

export { staticHtml };
