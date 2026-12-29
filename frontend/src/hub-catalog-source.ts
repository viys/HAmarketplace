/** Catalog source choices, ZIP preview and activation. */
import { html } from "lit";

import type { Catalog } from "./api";
import { formatLabel, labelsFor } from "./strings";
import {
  HubLightElement, action, emitHubEvent, nativeTabs, staticHtml,
  type PackagePreview, type SourceMode,
} from "./panel-controls";

class HubCatalogSource extends HubLightElement {
  static properties = {
    language: { attribute: false },
    catalog: { attribute: false },
    sourceMode: { attribute: false },
    sourceBusy: { type: Boolean },
    sourceSaving: { type: Boolean },
    packagePreview: { attribute: false },
  };

  declare language?: string;
  declare catalog?: Catalog;
  declare sourceMode: SourceMode;
  declare sourceBusy: boolean;
  declare sourceSaving: boolean;
  declare packagePreview?: PackagePreview;

  constructor() {
    super();
    this.sourceMode = "bundled";
    this.sourceBusy = false;
    this.sourceSaving = false;
  }

  render() {
    const t = labelsFor(this.language);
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
    return html`
      <form class="catalog-source" aria-label=${t.catalogSource}
        @submit=${(event: SubmitEvent) => {
          event.preventDefault();
          emitHubEvent(this, "hub-save-source", event);
        }}>
        ${nativeTabs ? html`
          <ha-tab-group tab-only .active=${this.sourceMode} aria-label=${t.catalogSource}
            @wa-tab-show=${(event: CustomEvent<{ name: SourceMode }>) => emitHubEvent(this, "hub-source-mode", event.detail.name)}>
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
                  .checked=${this.sourceMode === mode} @change=${() => emitHubEvent(this, "hub-source-mode", mode)}>${label}</label>`)}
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
            <input type="file" accept=".zip" ?disabled=${this.sourceBusy}
              @change=${(event: Event) => emitHubEvent(this, "hub-preview-zip", event)}></label>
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
}

if (!customElements.get("hub-catalog-source")) customElements.define("hub-catalog-source", HubCatalogSource);
