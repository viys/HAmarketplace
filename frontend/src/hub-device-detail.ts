/** Device or Supported model detail, including Blueprint, Quirk and card rows. */
import { html } from "lit";

import {
  haBlueprintsPath, haDevicePath,
  type Blueprint, type BlueprintLifecycleStatus, type Catalog, type CatalogDeviceDetail,
  type DashboardCard, type Device, type QuirkStatus, type SupportedDevice,
} from "./api";
import { labelsFor, type Label } from "./strings";
import { renderDashboardCards, renderNewBadge } from "./hub-cards";
import {
  HubLightElement, action, catalogLabel, emitHubEvent, formatVersions, renderProductImage, staticHtml,
  type Page,
} from "./panel-controls";

class HubDeviceDetail extends HubLightElement {
  static properties = {
    language: { attribute: false },
    page: { attribute: false },
    hassDevices: { attribute: false },
    device: { attribute: false },
    catalogDevice: { attribute: false },
    catalogDetail: { attribute: false },
    catalog: { attribute: false },
    catalogModelsOpen: { type: Boolean },
    supportedQuery: { attribute: false },
    deviceMatches: { attribute: false },
    blueprintStatuses: { attribute: false },
    blueprintBusy: { type: Boolean },
    quirk: { attribute: false },
    quirkRestart: { type: Boolean },
    quirkWorking: { type: Boolean },
    quirkError: { attribute: false },
    detailLoading: { type: Boolean },
    cards: { attribute: false },
    cardBusy: { type: Boolean },
    productImages: { attribute: false },
    deviceImageIds: { attribute: false },
    imageTick: { type: Number },
    announcement: { attribute: false },
  };

  declare language?: string;
  declare page: Page;
  declare hassDevices?: Record<string, unknown>;
  declare device?: Device;
  declare catalogDevice?: SupportedDevice;
  declare catalogDetail?: CatalogDeviceDetail;
  declare catalog?: Catalog;
  declare catalogModelsOpen: boolean;
  declare supportedQuery: string;
  declare deviceMatches: Blueprint[];
  declare blueprintStatuses: Record<string, BlueprintLifecycleStatus | null | undefined>;
  declare blueprintBusy: boolean;
  declare quirk?: QuirkStatus;
  declare quirkRestart: boolean;
  declare quirkWorking: boolean;
  declare quirkError?: Label;
  declare detailLoading: boolean;
  declare cards: DashboardCard[];
  declare cardBusy: boolean;
  declare productImages: Map<string, string>;
  declare deviceImageIds: Map<string, string>;
  declare imageTick: number;
  declare announcement?: Label;

  constructor() {
    super();
    this.page = "detail";
    this.catalogModelsOpen = false;
    this.supportedQuery = "";
    this.deviceMatches = [];
    this.blueprintStatuses = {};
    this.blueprintBusy = false;
    this.quirkRestart = false;
    this.quirkWorking = false;
    this.detailLoading = false;
    this.cards = [];
    this.cardBusy = false;
    this.productImages = new Map();
    this.deviceImageIds = new Map();
    this.imageTick = 0;
  }

  private imageUrl(id?: string) {
    void this.imageTick;
    return id ? this.productImages.get(id) : undefined;
  }

  private models() {
    return this.catalogDetail?.model ?? this.catalogDevice?.model;
  }

  /** Keep modified clicks native and let the parent save history before leaving. */
  private followDetailLink(event: MouseEvent) {
    if (event.defaultPrevented || event.button || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    const link = event.currentTarget as HTMLAnchorElement;
    emitHubEvent(this, "hub-follow-link", link.pathname + link.search);
  }

  /**
   * Import / Update → official import page (Override when present).
   * Linked name → select the installed file in HA to create an automation.
   * Delete → confirm and remove through the Hub lifecycle.
   */
  private renderBlueprints() {
    const t = labelsFor(this.language);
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
          const versions = status ? formatVersions(
            status.installed_version, status.available_version, status.update_available,
          ) : null;
          return html`<li class="card">
            <ha-icon class="detail-icon" icon="mdi:robot-outline" aria-hidden="true"></ha-icon>
            <div>
              <b>${link && !this.blueprintBusy ? html`
                <a class="detail-link" href=${link} @click=${this.followDetailLink}>${item.name}&nbsp;<ha-icon icon="mdi:arrow-top-right" aria-hidden="true"></ha-icon></a>` : item.name}${status ? renderNewBadge(this.page, this.device, "blueprint", item.id, t.newBadge) : null}</b>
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
                  @click=${() => emitHubEvent(this, "hub-retry-blueprint", item)}><span>${t.retry}</span></${action}>` : null}
              ${!imported && canOpenOfficial ? staticHtml`
                <${action} class="primary" appearance="filled" ?disabled=${this.blueprintBusy}
                  @click=${() => emitHubEvent(this, "hub-import-blueprint", item.id)}><span>${t.import}</span></${action}>` : null}
              ${imported && status?.update_available && canOpenOfficial ? staticHtml`
                <${action} class="primary" ?disabled=${this.blueprintBusy}
                  @click=${() => emitHubEvent(this, "hub-import-blueprint", item.id)}><span>${t.blueprintReimport}</span></${action}>` : null}
              ${imported && !item.test_only ? staticHtml`
                <${action} type="button" class="remove-action" variant="danger" appearance="plain" ?disabled=${this.blueprintBusy}
                  @click=${() => emitHubEvent(this, "hub-delete-blueprint", item)}><span>${t.blueprintRemove}</span></${action}>` : null}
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
    const t = labelsFor(this.language);
    const canStage = item.state === "idle";
    const writeDisabled = !item.zha_configured || this.quirkWorking;
    const present = !!item.installed_version;
    const versions = formatVersions(item.installed_version, item.available_version, item.update_available);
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
            <b>${this.device?.model ?? catalogLabel(this.models(), this.supportedQuery) ?? item.device_model}${renderNewBadge(this.page, this.device, "zha_quirk", item.extension_id, t.newBadge)}</b>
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
                @click=${() => emitHubEvent(this, "hub-change-quirk", "install")}><span>${t.quirkInstall}</span></${action}>` : null}
            ${canStage && present && item.update_available && !this.catalog?.local_preview ?
              staticHtml`<${action} class="primary" ?disabled=${writeDisabled}
                @click=${() => emitHubEvent(this, "hub-change-quirk", "update")}><span>${t.quirkUpdate}</span></${action}>` : null}
            ${canStage && present ?
              staticHtml`<${action} type="button" class="remove-action" variant="danger" appearance="plain" ?disabled=${this.quirkWorking}
                @click=${() => emitHubEvent(this, "hub-change-quirk", "remove")}><span>${t.quirkRemove}</span></${action}>` : null}
          </div>
        </div>
      </section>
    `;
  }

  render() {
    const t = labelsFor(this.language);
    const device = this.page === "detail" ? this.device : undefined;
    // HA may remove a device while its Hub detail is open. Offline devices stay registered.
    const registry = this.hassDevices;
    const devicePath = device && (!registry || Object.hasOwn(registry, device.id)) ? haDevicePath(device.id) : null;
    const row = this.catalogDevice;
    const detail = this.catalogDetail;
    if (!device && !row && !detail) return null;
    // Supported can show the selected row before the full model response arrives.
    const models = device ? undefined : detail?.model ?? row?.model;
    const title = device ? device.name : catalogLabel(models, this.supportedQuery);
    const subtitle = device ? device.model ?? t.unknown : detail?.manufacturer ?? row?.manufacturer;
    const integrations = device ? [device.integration] : detail?.integrations ?? row?.integrations ?? [];
    const imageId = device ? this.deviceImageIds.get(device.id) : row?.image_id;
    const empty = !this.deviceMatches.length && !this.quirk && !this.cards.length;
    return html`
      <div class="detail-layout">
        <ha-card class="device-hero" role="complementary">
          ${renderProductImage(imageId, this.imageUrl(imageId))}
          <div>
            ${device ? html`<h2>${title}</h2>` : html`
              <div class="supported-title" title=${models?.join(" / ") ?? ""}>
                <h2>${title}</h2>
                ${models && models.length > 1 ? html`<span class="variant-count muted">+${models.length - 1}</span>` : null}
              </div>
              ${models && models.length > 1 ? html`
                <!-- Keep aria-expanded on the focusable button. HA does not forward it. -->
                <button type="button" appearance="plain" aria-expanded=${this.catalogModelsOpen}
                  @click=${() => emitHubEvent(this, "hub-toggle-models")}>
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
                <${action} type="button" appearance="plain" @click=${() => emitHubEvent(this, "hub-open-source")}>
                  <span>${t.catalogSource}&nbsp;<ha-icon icon="mdi:arrow-top-right" aria-hidden="true"></ha-icon></span>
                </${action}>` : null}
            </ha-alert>` : null}
          ${this.detailLoading ? html`<p class="muted">${t.loading}</p>` : html`
            ${this.renderQuirkSection()}
            ${this.renderBlueprints()}
            ${renderDashboardCards({
              language: this.language, page: this.page, cards: this.cards, catalog: this.catalog,
              catalogDetail: this.catalogDetail, device: this.device, cardBusy: this.cardBusy, host: this,
            })}
            ${empty && !this.announcement ? html`
              <p class="muted">${device ? t.noDeviceExtensions : t.noModelExtensions}</p>` : null}
          `}
        </div>
      </div>
    `;
  }
}

if (!customElements.get("hub-device-detail")) customElements.define("hub-device-detail", HubDeviceDetail);
