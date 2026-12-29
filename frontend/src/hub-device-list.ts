/** My Devices and Supported Devices lists. */
import { html } from "lit";

import type { Device, SupportedDevice } from "./api";
import { countLabel, labelsFor } from "./strings";
import {
  DEFAULT_DEVICE_FILTERS, HubLightElement, action, catalogLabel, deviceSearch, emitHubEvent,
  entryChevron, nativeFields, nativeTabs, renderProductImage, search, staticHtml,
  type DeviceFilters,
} from "./panel-controls";

class HubDeviceList extends HubLightElement {
  static properties = {
    language: { attribute: false },
    homeSegment: { attribute: false },
    devices: { attribute: false },
    supportedDevices: { attribute: false },
    deviceFilters: { attribute: false },
    supportedQuery: { attribute: false },
    checkingUpdates: { type: Boolean },
    productImages: { attribute: false },
    deviceImageIds: { attribute: false },
    imageTick: { type: Number },
  };

  declare language?: string;
  declare homeSegment: "devices" | "supported";
  declare devices: Device[];
  declare supportedDevices: SupportedDevice[];
  declare deviceFilters: DeviceFilters;
  declare supportedQuery: string;
  declare checkingUpdates: boolean;
  declare productImages: Map<string, string>;
  declare deviceImageIds: Map<string, string>;
  declare imageTick: number;

  constructor() {
    super();
    this.homeSegment = "devices";
    this.devices = [];
    this.supportedDevices = [];
    this.deviceFilters = DEFAULT_DEVICE_FILTERS;
    this.supportedQuery = "";
    this.checkingUpdates = false;
    this.productImages = new Map();
    this.deviceImageIds = new Map();
    this.imageTick = 0;
  }

  private imageUrl(id?: string) {
    void this.imageTick;
    return id ? this.productImages.get(id) : undefined;
  }

  /** Filter the loaded inventory without changing its order or requesting device details. */
  private renderDeviceList() {
    const t = labelsFor(this.language);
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
      ["updates", t.updates, this.checkingUpdates ? "…" : updates.length],
      ["new", t.newFilter, added.length],
    ] as const;
    const setFilters = (next: DeviceFilters) => emitHubEvent(this, "hub-filters", next);
    return staticHtml`
      <div class="device-nav">
        <h2>${t.devices}</h2>
        <${action} type="button" appearance="plain" @click=${() => emitHubEvent(this, "hub-navigate", { page: "supported" })}>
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
                if (status !== this.deviceFilters.status) setFilters({ ...this.deviceFilters, status });
              }}>
              ${choices.map(([status, label, count]) => html`
                <ha-tab-group-tab slot="nav" panel=${status}>
                  ${label} <small class="variant-count">${count}</small>
                </ha-tab-group-tab>`)}
            </ha-tab-group>
          ` : choices.map(([status, label, count]) => html`
            <button type="button" aria-pressed=${filters.status === status}
              @click=${() => setFilters({ ...filters, status })}>
              ${label} <small class="variant-count">${count}</small>
            </button>`)}
          <${action} class="clear-filters" type="button" size="s" appearance="plain"
            accessible-label=${t.clearFilters} aria-label=${t.clearFilters} title=${t.clearFilters} ?inert=${!filtered} @click=${() => {
              setFilters(DEFAULT_DEVICE_FILTERS);
              // Clear disappears, so move focus to All without opening a mobile keyboard.
              this.querySelector<HTMLElement>(".device-filters :is(ha-tab-group-tab, button):first-child")?.focus();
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
                setFilters({ ...filters, query: (event.currentTarget as HTMLInputElement).value });
              }}></${deviceSearch}>`}
          ${nativeFields ? html`
            <ha-select aria-label=${t.integration} .options=${integrations} .value=${filters.integration}
              @selected=${(event: CustomEvent<{ value: DeviceFilters["integration"] }>) => {
                // HA reports the choice before the controlled value changes.
                setFilters({ ...filters, integration: event.detail.value });
              }}></ha-select>` : html`
            <select aria-label=${t.integration} @change=${(event: Event) => {
              const integration = (event.currentTarget as HTMLSelectElement).value as DeviceFilters["integration"];
              setFilters({ ...filters, integration });
            }}>
              ${integrations.map(({ value, label }) => html`
                <option .value=${value} .selected=${filters.integration === value}>${label}</option>`)}
            </select>`}
        </div>
      </div>
      ${rows.length ? html`<ul class="entries">${rows.map((item) => html`
        <li><button class="entry card" @click=${() => emitHubEvent(this, "hub-navigate", { page: "device", id: item.id, device: item })}>
          ${renderProductImage(this.deviceImageIds.get(item.id), this.imageUrl(this.deviceImageIds.get(item.id)))}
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
          !matches.length ? t.noFilterMatches : filters.status === "new" ? t.noNew : this.checkingUpdates ? t.loading : t.noUpdates}</p>`}
    `;
  }

  render() {
    const t = labelsFor(this.language);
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
              @input=${(event: InputEvent) => emitHubEvent(this, "hub-supported-query", (event.currentTarget as HTMLInputElement).value)}></${search}>`}
        </div>
        ${supportedRows.length ? html`<ul class="supported-grid">${supportedRows.map((item) => html`
          <li><button type="button" class="supported-product" @click=${() => emitHubEvent(this, "hub-navigate", { page: "model", id: item.id, model: item })}>
            <span class="supported-art">
              ${item.matched_count ? html`<span class="supported-owned"><ha-icon icon="mdi:check" aria-hidden="true"></ha-icon> ${t.inHome}: ${item.matched_count}</span>` : null}
              ${renderProductImage(item.image_id, this.imageUrl(item.image_id))}
            </span>
            <span class="supported-title" title=${item.model.join(" / ")}>
              <b>${catalogLabel(item.model, this.supportedQuery)}</b>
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
}

if (!customElements.get("hub-device-list")) customElements.define("hub-device-list", HubDeviceList);
