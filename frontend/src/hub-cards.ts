/** Shared Dashboard card markup for device, catalog and installed-card views. */
import { html } from "lit";

import type { Catalog, CatalogDeviceDetail, DashboardCard, Device, NewExtension } from "./api";
import { labelsFor } from "./strings";
import { action, emitHubEvent, formatVersions, staticHtml, type Page } from "./panel-controls";

/** Local ZIP updates require a newer version. Preserve digest-based remote releases. */
export function canUpdateCard(card: DashboardCard) {
  return card.state === "installed" && card.owned && !card.withdrawn && card.update_available;
}

/** Tag only newly available rows that loaded successfully for this device. */
export function renderNewBadge(
  page: Page, device: Device | undefined, type: NewExtension["type"], id: string, label: string,
) {
  if (page !== "detail" || !device?.new_extensions?.some(item => item.type === type && item.id === id)) {
    return null;
  }
  return html`<span class="new-badge" data-type=${type} data-id=${id}>${label}</span>`;
}

/** Use the same actions and status in device, catalog, and installed-card views. */
export function renderDashboardCards(options: {
  language?: string;
  page: Page;
  cards: DashboardCard[];
  catalog?: Catalog;
  catalogDetail?: CatalogDeviceDetail;
  device?: Device;
  cardBusy: boolean;
  host: EventTarget;
}) {
  const { language, page, cards, catalog, catalogDetail, device, cardBusy, host } = options;
  if (!cards.length) return null;
  const t = labelsFor(language);
  const detail = page === "detail" || page === "catalog";
  const heading = detail ? t.detailCards : t.dashboardCards;
  return html`<section aria-label=${heading}>
    <h3>${heading}</h3>
    ${cards.map((card) => {
      const integrations = page === "catalog"
        ? catalogDetail?.dashboard.find((item) => item.id === card.id)?.integrations
        : undefined;
      const version = formatVersions(
        card.installed_version, card.available_version, !!card.update_available, page === "cards",
      );
      return html`<article class="card">
      ${detail ? html`
        <ha-icon class="detail-icon" icon="mdi:view-dashboard-outline" aria-hidden="true"></ha-icon>` : null}
      <div>
        <b>${card.title}${card.installable === false ? null : renderNewBadge(page, device, "dashboard_card", card.id, t.newBadge)}</b>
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
          <${action} appearance="outlined" @click=${() => emitHubEvent(host, "hub-reload-cards")}>
            <span>${t.retry}</span>
          </${action}>` : null}
        ${detail && card.state === "available"
          && card.installable !== false && !catalog?.local_preview ? staticHtml`
          <${action} class="primary" appearance="filled" ?disabled=${cardBusy} @click=${() => emitHubEvent(host, "hub-change-card", { card, remove: false })}>
            <span>${t.quirkInstall}</span>
          </${action}>` : null}
        ${detail && canUpdateCard(card) && card.installable !== false && !catalog?.local_preview ? staticHtml`
          <${action} class="primary" ?disabled=${cardBusy} @click=${() => emitHubEvent(host, "hub-change-card", { card, remove: false })}>
            <span>${t.quirkUpdate}</span>
          </${action}>` : null}
        ${card.owned && card.state !== "yaml_pending" ? staticHtml`
          <${action} type="button" class="remove-action" variant="danger" appearance="plain" ?disabled=${cardBusy} @click=${() => emitHubEvent(host, "hub-change-card", { card, remove: true })}>
            <span>${t.quirkRemove}</span>
          </${action}>` : null}
      </div>
    </article>`;
    })}
  </section>`;
}
