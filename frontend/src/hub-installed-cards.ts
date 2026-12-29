/** Installed Dashboard card management page. */
import { html } from "lit";

import type { Catalog, DashboardCard } from "./api";
import { labelsFor } from "./strings";
import { renderDashboardCards } from "./hub-cards";
import { HubLightElement } from "./panel-controls";

class HubInstalledCards extends HubLightElement {
  static properties = {
    language: { attribute: false },
    cards: { attribute: false },
    catalog: { attribute: false },
    cardBusy: { type: Boolean },
  };

  declare language?: string;
  declare cards: DashboardCard[];
  declare catalog?: Catalog;
  declare cardBusy: boolean;

  constructor() {
    super();
    this.cards = [];
    this.cardBusy = false;
  }

  render() {
    const t = labelsFor(this.language);
    return html`
      ${renderDashboardCards({
        language: this.language, page: "cards", cards: this.cards, catalog: this.catalog,
        cardBusy: this.cardBusy, host: this,
      }) ?? html`<p>${t.noCards}</p>`}
    `;
  }
}

if (!customElements.get("hub-installed-cards")) customElements.define("hub-installed-cards", HubInstalledCards);
