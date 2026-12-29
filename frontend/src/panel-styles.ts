import { css } from "lit";

/** Hub panel layout, theme tokens and responsive rules. */
export const panelStyles = css`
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

    /* Internal hosts stay transparent so header and content keep the panel layout. */
    hub-app-bar, hub-device-list, hub-device-detail, hub-installed-cards, hub-catalog-source {
      display: contents;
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
    .new-badge, .fixture, .supported-owned,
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
    .muted, .summary, .fixture, .detail-groups h3 small { color: var(--hub-secondary); }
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
    /* Hosts wrap the old main children, so keep these gaps on the list and cards pages. */
    hub-device-list > .entries li + li,
    hub-installed-cards > section > .card + .card { margin-top: 0.55rem; }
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
