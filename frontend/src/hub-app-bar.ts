/** Hub title bar, back control and more-actions menu. */
import { html, nothing } from "lit";

import {
  HubLightElement, emitHubEvent, icon, mdiArrowLeft, mdiArrowRight, mdiMenu,
  nativeMenu, officialBack, officialSidebar, staticHtml, toolbarIcon,
} from "./panel-controls";
import type { Catalog } from "./api";
import { labelsFor } from "./strings";

class HubAppBar extends HubLightElement {
  static properties = {
    language: { attribute: false },
    scrolled: { type: Boolean },
    show: { attribute: false },
    heading: { attribute: false },
    headingTitle: { attribute: false },
    back: { type: Boolean },
    backLabel: { attribute: false },
    backDisabled: { type: Boolean },
    showSidebarToggle: { type: Boolean },
    menuOpen: { type: Boolean },
    catalog: { attribute: false },
  };

  declare language?: string;
  declare scrolled: boolean;
  declare show: string;
  declare heading: string;
  declare headingTitle: string;
  declare back: boolean;
  declare backLabel: string;
  declare backDisabled: boolean;
  declare showSidebarToggle: boolean;
  declare menuOpen: boolean;
  declare catalog?: Catalog;

  constructor() {
    super();
    this.scrolled = false;
    this.show = "loading";
    this.heading = "";
    this.headingTitle = "";
    this.back = false;
    this.backLabel = "";
    this.backDisabled = false;
    this.showSidebarToggle = false;
    this.menuOpen = false;
  }

  /** Let HA handle focus and dismissal while the Hub tracks badge visibility. */
  private renderMenu() {
    const t = labelsFor(this.language);
    const items = [
      ...(this.catalog?.developer ? [{ id: "source", label: t.catalogSource }] : []),
      { id: "download", label: t.download },
      { id: "cards", label: t.installedCards },
    ];
    const dots = html`
      <svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
        <circle cx="12" cy="6" r="2"/><circle cx="12" cy="12" r="2"/><circle cx="12" cy="18" r="2"/>
      </svg>`;
    const choose = (id: string) => emitHubEvent(this, "hub-menu", id);
    if (!nativeMenu) return html`
      <button type="button" class="menu-toggle" aria-label=${t.moreActions} aria-haspopup="menu"
        popovertarget="more-actions">${dots}</button>
      <div id="more-actions" popover="auto" role="menu"
        @toggle=${(event: ToggleEvent) => emitHubEvent(this, "hub-menu-open", event.newState === "open")}
        @keydown=${(event: KeyboardEvent) => {
          // The browser closes the popover but can drop focus inside a shadow root.
          if (event.key === "Escape") this.querySelector<HTMLElement>(".menu-toggle")?.focus();
        }}>
        ${items.map(item => html`<button role="menuitem" type="button" @click=${() => choose(item.id)}>${item.label}</button>`)}
      </div>`;

    // Both keyboard and pointer activation emit wa-select. Do not also handle item clicks.
    return staticHtml`
      <ha-dropdown placement="bottom-end" .open=${this.menuOpen}
        @wa-show=${() => emitHubEvent(this, "hub-menu-open", true)}
        @wa-hide=${() => emitHubEvent(this, "hub-menu-open", false)}
        @wa-select=${(event: CustomEvent<{ item: { value: string } }>) => choose(event.detail.item.value)}>
        <${icon} slot="trigger" class="menu-toggle" type="button" aria-haspopup="menu"
          label=${t.moreActions} aria-label=${t.moreActions}>${dots}</${icon}>
        ${items.map(item => html`<ha-dropdown-item value=${item.id}>${item.label}</ha-dropdown-item>`)}
      </ha-dropdown>`;
  }

  render() {
    const t = labelsFor(this.language);
    return html`
      <header class=${this.scrolled ? "scrolled" : ""}>
        ${this.back ? (officialBack ? html`
          <ha-icon-button-arrow-prev class="back-button" .disabled=${this.backDisabled}
            .label=${this.backLabel} @click=${() => emitHubEvent(this, "hub-back")}></ha-icon-button-arrow-prev>` : staticHtml`
          <${icon} class="back-button" type="button" ?disabled=${this.backDisabled}
            label=${this.backLabel} aria-label=${this.backLabel} .path=${document.dir === "rtl" ? mdiArrowRight : mdiArrowLeft}
            @click=${() => emitHubEvent(this, "hub-back")}>${toolbarIcon(document.dir === "rtl" ? mdiArrowRight : mdiArrowLeft)}</${icon}>`)
        : this.showSidebarToggle ? (officialSidebar ? html`
          <ha-menu-button class="sidebar-toggle"></ha-menu-button>` : staticHtml`
          <${icon} class="sidebar-toggle" type="button" label=${t.sidebarToggle} aria-label=${t.sidebarToggle}
            .path=${mdiMenu} @click=${() => emitHubEvent(this, "hub-toggle-sidebar")}>${toolbarIcon(mdiMenu)}</${icon}>`) : null}
        <h1 title=${this.headingTitle}>${this.heading}</h1>
        ${this.show === "ready" ? this.renderMenu() : nothing}
      </header>
    `;
  }
}

if (!customElements.get("hub-app-bar")) customElements.define("hub-app-bar", HubAppBar);
