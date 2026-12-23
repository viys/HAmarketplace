/**
 * SONOFF SNZB-02UL Memo v0.0.3 | SPDX-License-Identifier: Apache-2.0
 * Home Assistant 备忘录卡片单文件版
 * 1. 将本文件复制到 /config/www/snzb-02ul-memo-card.js。
 * 2. 在仪表盘资源中添加 JavaScript 模块 /local/snzb-02ul-memo-card.js?v=0.0.3
 *    如果已加载同名卡片，请更新原有资源，避免重复注册。刷新整个页面。
 * 3. 添加 SNZB-02UL Memo 卡片，或使用手动卡片配置
 *    type: custom:snzb-02ul-memo-card
 * 4. 如需发送，请在可视化编辑器中重新选择目标 ZHA 设备，开启备忘录页并唤醒设备。
 *    发送需要支持 memo: JSON 和 0xFC11/0x2030 的 ZHA Quirk。Z2M 仅支持编辑、预览和复制。
 *    草稿保存在当前浏览器中，不随此文件迁移。
 */
/** SONOFF SNZB-02UL memo editor. The draft stays local until an explicit action. */
const TAG = "snzb-02ul-memo-card";
const COLS = 15;
const ROWS = 4;
const ROW_PATTERN = new RegExp(`.{1,${COLS}}`, "g");
// Survives Lovelace card replacement in this tab, even when storage is unavailable.
const tabDrafts = new Map();

const zh = {
  title: "备忘录", device: "选择 SNZB-02UL", preview: "屏幕预览", left: "左对齐", center: "居中",
  text: "备忘内容", placeholder: "在此输入…", copy: "复制分行文本", send: "发送到设备",
  rules: "每行 15 个字符，自动换行，最多 4 行。支持英文、数字、半角标点和空格。",
  invalid: "仅支持可打印 ASCII 字符和换行，本次输入未保留。",
  full: "超出 4 行，本次输入未保留。空行也占一行。",
  saved: "已保存到本机", restored: "已恢复草稿", temporary: "仅当前标签页有效，刷新会丢失",
  storageError: "无法读取本地草稿", noUser: "等待 HA 用户信息",
  ready: "发送前请唤醒设备。需安装支持备忘录的 ZHA Quirk，并单独开启备忘录页。",
  local: "当前仅预览。可在卡片设置中选择 ZHA 设备以发送。",
  copied: "已复制，包含自动换行。", copyError: "无法复制，请检查浏览器剪贴板权限。",
  sending: "正在发送…", sent: "已提交给 ZHA，请在设备上确认。",
  failed: "发送失败，请检查设备是否唤醒及 Quirk 是否支持 0x2030。",
};
const en = {
  title: "Memo", device: "Select SNZB-02UL", preview: "Screen preview", left: "Align left", center: "Center",
  text: "Memo text", placeholder: "Type here…", copy: "Copy lines", send: "Send to device",
  rules: "15 characters per line, 4 lines max. Printable ASCII only. Spaces count and text wraps automatically.",
  invalid: "Edit rejected. Only printable ASCII and line breaks are supported.",
  full: "Edit rejected. Only 4 lines fit, including blank lines.",
  saved: "Saved locally", restored: "Draft restored", temporary: "Tab only, lost on reload",
  storageError: "Unable to read local draft", noUser: "Waiting for HA user",
  ready: "Wake the device before sending. Requires a memo-enabled ZHA quirk. Enable the memo page separately.",
  local: "Preview only. Select a ZHA device in the card settings to send.",
  copied: "Copied with line breaks.", copyError: "Copy failed. Check clipboard permissions.",
  sending: "Sending…", sent: "Submitted to ZHA. Check the device to confirm.",
  failed: "Send failed. Check that the device is awake and the quirk supports 0x2030.",
};

/** Match the Hub's ZHA model or Zigbee2MQTT model ID, never a display name. */
function is02ul(device) {
  return device?.manufacturer?.toUpperCase() === "SONOFF" &&
    (device.model === "SNZB-02UL" || device.model_id === "SNZB-02UL");
}

/** Validate edits and stored drafts alike. Keep manual breaks, including trailing blank lines. */
function wrapMemo(text) {
  if (typeof text !== "string" || text.length > ROWS * COLS + ROWS - 1 || /[^\x20-\x7e\n]/.test(text)) return null;
  const lines = text.split("\n").flatMap(line => line.match(ROW_PATTERN) || [""]);
  return lines.length <= ROWS ? lines : null;
}

class Snzb02ulMemoCard extends HTMLElement {
  /** Start in preview mode without implicitly choosing a write target. */
  static getStubConfig() { return {}; }

  /** Use the same visual device-picker workflow as the schedule card. */
  static getConfigElement() { return document.createElement(TAG + "-editor"); }

  /** Estimate the height in Lovelace masonry units. */
  getCardSize() { return 11; }

  /** A previously created card can be reattached with the same user and device. */
  connectedCallback() {
    if (this._hass) this._updateTarget(true);
  }

  /** Changing the target must not forward an old draft to a different device. */
  setConfig(config) {
    this._deviceId = config.device_id;
    if (this._hass) this._updateTarget();
  }

  /** HA pushes frequent state changes. Keep the textarea, caret and canvas intact. */
  set hass(hass) {
    const changed = !this._hass || this._hass.user?.id !== hass.user?.id ||
      this._hass.devices?.[this._deviceId] !== hass.devices?.[this._deviceId];
    this._hass = hass;
    if (!this.shadowRoot) this._render();
    if (changed) this._updateTarget();
  }

  /** Resolve the configured registry entry again if HA updates its identifiers. */
  _updateTarget(reconnect = false) {
    const device = this._hass.devices?.[this._deviceId];
    const valid = is02ul(device);
    const ieee = valid && device.model === "SNZB-02UL" &&
      device.identifiers?.find(([domain]) => domain === "zha")?.[1];
    this._ieee = /^([0-9a-f]{2}:){7}[0-9a-f]{2}$/i.test(ieee) ? ieee : null;
    this._send.hidden = !this._ieee;
    this._hint.textContent = this._ieee ? this._t.ready : this._t.local;
    this._name.textContent = valid ? device.name_by_user || device.name || device.model_id || device.model : "SNZB-02UL";

    // Unbound previews share a draft within a dashboard, separate from any device.
    const user = this._hass.user?.id;
    const target = this._deviceId || "preview:" + location.pathname.split("/")[1];
    const key = user ? `${TAG}:${user}:${target}` : null;
    if (!reconnect && this._draftKey === key) return;
    this._draftKey = key;
    this._input.disabled = !key;
    this._draftState.textContent = key ? "" : this._t.noUser;
    let saved = tabDrafts.get(key);
    if (key && !saved) {
      try {
        saved = JSON.parse(localStorage.getItem(key));
      } catch {
        this._draftState.textContent = this._t.storageError;
      }
    }
    const validDraft = wrapMemo(saved?.text) && (saved.alignment === 0 || saved.alignment === 1);
    if (saved) {
      this._draftState.textContent = !validDraft ? this._t.storageError :
        saved.temporary ? this._t.temporary : this._t.restored;
    }
    this._input.value = validDraft ? saved.text : "";
    const left = validDraft && saved.alignment === 0;
    this._left.setAttribute("aria-pressed", !!left);
    this._center.setAttribute("aria-pressed", !left);
    this._edit(false);
  }

  /** Create controls once. Only static, local translations enter the template. */
  _render() {
    const t = this._t = this._hass.language?.startsWith("zh") ? zh : en;
    const root = this.attachShadow({ mode: "open" });
    root.innerHTML = `
      <style>
        ha-card { display:grid; grid-template-columns:minmax(0,1fr); gap:14px; padding:18px; color:var(--primary-text-color); }
        header, footer, .row { display:flex; align-items:center; gap:10px; flex-wrap:wrap; }
        header div { flex:1; min-width:0; }
        strong { font-size:19px; font-weight:500; }
        small, #count, #hint, #status { color:var(--secondary-text-color); font-size:13px; line-height:1.45; }
        #name { display:block; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
        button { cursor:pointer; border:0; border-radius:10px; padding:0 14px; min-height:40px;
          font:inherit; font-weight:500; background:var(--secondary-background-color); color:inherit; }
        button:disabled { cursor:default; opacity:.5; }
        button:hover:enabled { filter:brightness(.95); }
        #send, button[aria-pressed=true] { background:var(--primary-color); color:var(--text-primary-color,white); }
        header button { width:40px; padding:0; }
        header svg { width:20px; vertical-align:middle; stroke:currentColor; stroke-width:2; }
        .screen { position:relative; background:#ecefe7; border:5px solid #303734; border-radius:12px;
          box-shadow:inset 0 1px 5px #0003; width:100%; max-width:460px; margin:auto; box-sizing:border-box; }
        canvas { display:block; width:100%; }
        .screen svg { position:absolute; inset:0; width:100%; color:#222825; }
        .row { justify-content:space-between; font-weight:500; }
        .editor { padding:10px 12px; border:1px solid var(--divider-color,#aaa); border-radius:10px;
          display:flex; gap:14px; cursor:text; overflow:auto; }
        .editor:focus-within { outline:2px solid var(--primary-color); outline-offset:-1px; }
        .numbers { color:var(--secondary-text-color); font:13px/26px monospace; user-select:none;
          border-right:1px solid var(--divider-color,#aaa); padding-right:12px; }
        /* Soft wrap keeps manual breaks distinct so deleting or inserting reflows a paragraph. */
        textarea { font:18px/26px "Courier New",monospace; font-variant-ligatures:none; letter-spacing:0;
          width:${COLS + 0.25}ch; flex:none; height:104px; white-space:break-spaces; line-break:anywhere;
          word-break:break-all; overflow:hidden; resize:none; background:none; color:inherit;
          padding:0; border:none; outline:none; margin:0; }
        footer { justify-content:flex-end; }
        #status:empty { display:none; }
        #status.error { color:var(--error-color,#c33); }
      </style>
      <ha-card>
        <header>
          <div><strong>${t.title}</strong><small id="name"></small></div>
          <button id="left" title="${t.left}" aria-label="${t.left}" aria-pressed="false">
            <svg viewBox="0 0 20 20" aria-hidden="true"><path d="M1 3h18M1 8h12M1 13h18M1 18h12"/></svg>
          </button>
          <button id="center" title="${t.center}" aria-label="${t.center}" aria-pressed="true">
            <svg viewBox="0 0 20 20" aria-hidden="true"><path d="M1 3h18M4 8h12M1 13h18M4 18h12"/></svg>
          </button>
        </header>
        <div class="screen">
          <canvas width="592" height="256" role="img"></canvas>
          <svg viewBox="0 0 296 128" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2">
            <circle cx="20" cy="20" r="10"/><path d="M14 15h11l-10 10h11"/>
            <rect x="9" y="98" width="19" height="12" rx="2"/><path d="M31 102v4M13 101v6m4-6v6m4-6v6"/>
          </svg>
        </div>
        <div class="row">
          <label for="memo">${t.text} <small>v0.0.3</small></label>
          <small id="draft-state"></small><span id="count"></span>
        </div>
        <label class="editor">
          <span class="numbers" aria-hidden="true">1<br>2<br>3<br>4</span>
          <textarea id="memo" rows="${ROWS}" cols="${COLS}" dir="ltr" placeholder="${t.placeholder}" aria-label="${t.text}"
            spellcheck="false" autocapitalize="off" autocomplete="off" autocorrect="off"></textarea>
        </label>
        <small>${t.rules}</small>
        <footer><button id="copy">${t.copy}</button><button id="send">${t.send}</button></footer>
        <div id="hint"></div>
        <div id="status" role="status"></div>
      </ha-card>`;
    this._input = root.querySelector("textarea");
    this._canvas = root.querySelector("canvas");
    this._copy = root.querySelector("#copy");
    this._send = root.querySelector("#send");
    this._name = root.querySelector("#name");
    this._hint = root.querySelector("#hint");
    this._draftState = root.querySelector("#draft-state");
    this._status = root.querySelector("#status");
    this._center = root.querySelector("#center");
    this._left = root.querySelector("#left");
    this._input.onbeforeinput = () => {
      this._selection = [this._input.selectionStart, this._input.selectionEnd];
    };
    this._input.oninput = event => { if (!event.isComposing) this._edit(); };
    this._input.oncompositionend = () => this._edit();
    this._center.onclick = this._left.onclick = event => {
      this._center.setAttribute("aria-pressed", event.currentTarget === this._center);
      this._left.setAttribute("aria-pressed", event.currentTarget === this._left);
      this._edit();
    };
    this._copy.onclick = () => this._submit(false);
    this._send.onclick = () => this._submit(true);
  }

  /** Reject invalid edits as a unit. Restoring a draft must never overwrite storage. */
  _edit(save = true) {
    const text = this._input.value;
    const lines = wrapMemo(text);
    if (!lines) {
      this._input.value = this._draft;
      if (this._selection) this._input.setSelectionRange(...this._selection);
      this._status.className = "error";
      this._status.textContent = /[^\x20-\x7e\n]/.test(text) ? this._t.invalid : this._t.full;
      return;
    }
    this._draft = text;
    this._text = lines.join("\n");
    this._alignment = Number(this._center.getAttribute("aria-pressed") === "true");
    this._status.textContent = "";
    this._status.className = "";
    if (save && this._draftKey) {
      // Keep raw input for reflow. Check persistence independently of ZHA send status.
      const key = this._draftKey;
      const draft = { text, alignment: this._alignment };
      const raw = text ? JSON.stringify(draft) : null;
      try {
        if (text) localStorage.setItem(key, raw);
        else localStorage.removeItem(key);
        draft.temporary = localStorage.getItem(key) !== raw;
      } catch {
        draft.temporary = true;
      }
      // An empty temporary draft masks a stale value if removal failed.
      if (text || draft.temporary) tabDrafts.set(key, draft);
      else tabDrafts.delete(key);
      this._draftState.textContent = draft.temporary ? this._t.temporary : text ? this._t.saved : "";
    }
    this._send.disabled = this._copy.disabled = this._busy || !text.trim();
    this.shadowRoot.querySelector("#count").textContent = `${lines.join("").length} / ${ROWS * COLS}`;

    // Match zdfEpdDrawNotePage's fixed 16×24 cells and 26 px row pitch at 2× resolution.
    const ctx = this._canvas.getContext("2d");
    ctx.setTransform(2, 0, 0, 2, 0, 0);
    ctx.clearRect(0, 0, 296, 128);
    ctx.fillStyle = "#171c18";
    ctx.font = "bold 20px Arial, sans-serif";
    ctx.textAlign = "center";
    lines.forEach((line, row) => {
      const left = 48 + (this._alignment ? (COLS - line.length) * 8 : 0);
      for (let col = 0; col < line.length; col++) {
        ctx.fillText(line[col], left + col * 16 + 8, 13 + row * 26 + 19, 16);
      }
    });
    this._canvas.setAttribute("aria-label", this._t.preview + " " + this._text);
  }

  /** Copy or send exactly the previewed lines. The ZHA quirk owns TLV validation and fragmentation. */
  async _submit(send) {
    if (this._busy || !this._text.trim() || (send && !this._ieee)) return;
    const deviceId = this._deviceId;
    this._busy = this._input.readOnly = this._center.disabled = this._left.disabled = true;
    this._copy.disabled = this._send.disabled = true;
    this._status.className = "";
    this._status.textContent = send ? this._t.sending : "";
    try {
      if (send) {
        await this._hass.callService("zha", "set_zigbee_cluster_attribute", {
          ieee: this._ieee, endpoint_id: 1, cluster_id: 0xfc11, cluster_type: "in", attribute: 0x2030,
          value: "memo:" + JSON.stringify({ text: this._text, alignment: this._alignment }),
        });
      } else if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(this._text);
      } else {
        // Local HTTP dashboards may lack the secure Clipboard API. Copy the actual line breaks.
        const { selectionStart, selectionEnd } = this._input;
        this._input.oncopy = event => {
          event.clipboardData.setData("text/plain", this._text);
          event.preventDefault();
        };
        this._input.select();
        try {
          if (!document.execCommand("copy")) throw new Error("Clipboard unavailable");
        } finally {
          this._input.oncopy = null;
          this._input.setSelectionRange(selectionStart, selectionEnd);
        }
      }
      if (deviceId === this._deviceId) this._status.textContent = send ? this._t.sent : this._t.copied;
    } catch {
      if (deviceId === this._deviceId) {
        this._status.className = "error";
        this._status.textContent = send ? this._t.failed : this._t.copyError;
      }
    } finally {
      this._busy = this._input.readOnly = this._center.disabled = this._left.disabled = false;
      this._copy.disabled = this._send.disabled = !this._text.trim();
    }
  }
}

class Snzb02ulMemoEditor extends HTMLElement {
  /** Restore the device selected in Lovelace. */
  setConfig(config) {
    this._config = config;
    if (this._picker) this._picker.value = config.device_id || "";
  }

  /** Limit the optional target to SONOFF SNZB-02UL devices. */
  set hass(hass) {
    if (!this._picker) {
      const picker = this._picker = document.createElement("ha-device-picker");
      picker.label = (hass.language?.startsWith("zh") ? zh : en).device;
      picker.deviceFilter = is02ul;
      picker.value = this._config?.device_id || "";
      picker.addEventListener("value-changed", event => {
        const config = { ...this._config };
        if (event.detail.value) config.device_id = event.detail.value;
        else delete config.device_id;
        this.dispatchEvent(new CustomEvent("config-changed", {
          detail: { config }, bubbles: true, composed: true,
        }));
      });
      this.append(picker);
    }
    this._picker.hass = hass;
  }
}

if (!customElements.get(TAG)) {
  // A different tab can update or clear a draft while this dashboard is hidden.
  window.addEventListener("storage", event => {
    if (event.key === null) tabDrafts.clear();
    else tabDrafts.delete(event.key);
  });
  customElements.define(TAG + "-editor", Snzb02ulMemoEditor);
  customElements.define(TAG, Snzb02ulMemoCard);
  window.customCards ??= [];
  window.customCards.push({
    type: TAG, name: "SNZB-02UL Memo", preview: true,
    description: "Compose and preview a four-line memo for SONOFF SNZB-02UL.",
  });
}

/*
以下两条记录供移植回 Device Hub 扩展仓库时使用，HA 手动安装无需拆分。
如目标仓库已有该设备，请合并 dashboard 条目，保留目标仓库其他扩展。

dashboard/local/snzb-02ul-memo-card/card.json
{
  "id": "snzb-02ul-memo-card",
  "title": "SNZB-02UL Memo",
  "author": "SONOFF",
  "license": "Apache-2.0",
  "integrations": ["zha", "mqtt"]
}

devices/snzb-02ul.json
{
  "id": "snzb-02ul",
  "manufacturer": "SONOFF",
  "model": "SNZB-02UL",
  "match_rules": [
    {
      "id": "zha-snzb-02ul",
      "integration": "zha",
      "predicates": {
        "manufacturer": "SONOFF",
        "model": "SNZB-02UL"
      }
    },
    {
      "id": "mqtt-snzb-02ul",
      "integration": "mqtt",
      "predicates": {
        "manufacturer": "SONOFF",
        "model_id": "SNZB-02UL"
      }
    }
  ],
  "blueprints": [],
  "quirks": [
    "sonoff/snzb02ul"
  ],
  "dashboard": [
    "local/snzb-02ul-memo-card"
  ]
}
*/
