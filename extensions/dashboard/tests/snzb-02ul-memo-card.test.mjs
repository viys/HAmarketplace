import assert from "node:assert/strict";
import { before, beforeEach, describe, it, mock } from "node:test";

const tag = "snzb-02ul-memo-card";
const ieee = "00:11:22:33:44:55:66:77";
const zha = { manufacturer: "Sonoff", model: "SNZB-02UL", identifiers: [["zha", ieee]] };
const mqtt = { manufacturer: "SONOFF", model_id: "SNZB-02UL", identifiers: [["mqtt", "display"]] };
const storage = new Map();
const registry = new Map();

/** Provide the controls used by the actual card, without a browser or HA server. */
class Element extends EventTarget {
  attributes = new Map();
  setAttribute(name, value) { this.attributes.set(name, String(value)); }
  getAttribute(name) { return this.attributes.get(name); }
  append(child) { this.firstChild = child; }
  select() { this.setSelectionRange(0, this.value.length); }
  setSelectionRange(start, end) { this.selectionStart = start; this.selectionEnd = end; }

  /** Resolve the card's selectors against its template and record canvas draws. */
  attachShadow() {
    const controls = new Map();
    const context = { setTransform() {}, clearRect() {}, fillText: mock.fn() };
    this.shadowRoot = {
      querySelector(selector) {
        const token = selector.startsWith("#") ? 'id="' + selector.slice(1) + '"' : "<" + selector;
        if (!this.innerHTML.includes(token)) return null;
        if (!controls.has(selector)) controls.set(selector, new Element());
        const control = controls.get(selector);
        if (selector === "canvas") control.getContext = () => context;
        return control;
      },
    };
    return this.shadowRoot;
  }
}

let Card, card, input, hass;

before(async () => {
  globalThis.HTMLElement = Element;
  globalThis.window = new EventTarget();
  globalThis.location = { pathname: "/lovelace/room" };
  globalThis.customElements = {
    get: name => registry.get(name),
    define: (name, type) => registry.set(name, type),
  };
  globalThis.document = { createElement: name => new (registry.get(name) ?? Element)() };
  await import("../sonoff/snzb-02ul-memo-card.js");
  Card = registry.get(tag);
});

beforeEach(() => {
  storage.clear();
  window.dispatchEvent(Object.assign(new Event("storage"), { key: null }));
  Object.defineProperty(globalThis, "localStorage", { configurable: true, value: {
    getItem: key => storage.get(key) ?? null,
    setItem: (key, value) => storage.set(key, value),
    removeItem: key => storage.delete(key),
  } });
  navigator.clipboard = undefined;
  hass = { user: { id: "alice" }, devices: { a: zha, b: mqtt }, callService: mock.fn() };
  card = new Card();
  card.setConfig({ device_id: "a" });
  card.hass = hass;
  input = card.shadowRoot.querySelector("textarea");
});

/** Simulate a single edit, including the selection saved before a paste. */
function edit(text) {
  input.onbeforeinput();
  input.value = text;
  input.oninput({ isComposing: false });
}

describe("SNZB-02UL memo card", () => {
  it("registers once and emits device picker changes without losing other settings", async () => {
    await import("../sonoff/snzb-02ul-memo-card.js?reload");
    assert.deepEqual(window.customCards.map(item => item.type), [tag]);
    assert.deepEqual(Card.getStubConfig(), {});
    assert.equal(card.getCardSize(), 11);
    const editor = Card.getConfigElement();
    editor.setConfig({ device_id: "a", title: "Room" });
    editor.hass = { ...hass, language: "zh-CN" };
    const picker = editor.firstChild;
    assert.equal(picker.value, "a");
    assert.equal(picker.deviceFilter(zha), true);
    assert.equal(picker.deviceFilter(mqtt), true);
    assert.equal(picker.deviceFilter({ ...zha, manufacturer: "Other" }), false);
    assert.equal(picker.deviceFilter({ ...zha, model: "SNZB-02D" }), false);
    const changes = [];
    editor.addEventListener("config-changed", event => changes.push(event.detail.config));
    for (const value of ["b", ""]) {
      picker.dispatchEvent(new CustomEvent("value-changed", { detail: { value } }));
    }
    assert.deepEqual(changes, [{ device_id: "b", title: "Room" }, { title: "Room" }]);
    editor.setConfig({});
    editor.hass = hass;
    assert.equal(picker.value, "");
    assert.equal(picker.hass, hass);
  });

  it("starts unconfigured in preview mode and localizes the card and picker", () => {
    const preview = new Card();
    preview.setConfig(Card.getStubConfig());
    preview.hass = { ...hass, language: "zh-CN" };
    assert.equal(preview._send.hidden, true);
    assert.match(preview._hint.textContent, /仅预览/);
    const editor = Card.getConfigElement();
    editor.hass = hass;
    assert.equal(editor.firstChild.label, "Select SNZB-02UL");
    assert.equal(editor.firstChild.value, "");
  });

  it("accepts four full rows and rejects an entire invalid paste or composition", () => {
    const full = "123456789012345";
    const text = Array(4).fill(full).join("\n");
    edit(text);
    assert.equal(card.shadowRoot.querySelector("#count").textContent, "60 / 60");
    input.setSelectionRange(3, 6);
    for (const invalid of [text + "x", "a\nb\nc\nd\n", "x".repeat(61), "a\tb", "中文"]) {
      edit(invalid);
      assert.equal(input.value, text);
      assert.equal(card._status.className, "error");
      assert.deepEqual([input.selectionStart, input.selectionEnd], [3, 6]);
    }
    input.value = "拼";
    input.oninput({ isComposing: true });
    assert.equal(input.value, "拼");
    input.oncompositionend();
    assert.equal(input.value, text);
    assert.equal(hass.callService.mock.callCount(), 0);
  });

  it("sends the wrapped preview with manual blank lines and the selected alignment", async () => {
    edit("123456789012345A\n\nB");
    const ctx = card._canvas.getContext("2d");
    assert.deepEqual(ctx.fillText.mock.calls.at(-1).arguments, ["B", 168, 110, 16]);
    card._left.onclick({ currentTarget: card._left });
    assert.deepEqual(ctx.fillText.mock.calls.at(-1).arguments, ["B", 56, 110, 16]);
    assert.equal(hass.callService.mock.callCount(), 0);
    await card._send.onclick();
    assert.equal(hass.callService.mock.callCount(), 1);
    assert.deepEqual(hass.callService.mock.calls[0].arguments, ["zha", "set_zigbee_cluster_attribute", {
      ieee, endpoint_id: 1, cluster_id: 0xfc11, cluster_type: "in", attribute: 0x2030,
      value: "memo:" + JSON.stringify({ text: "123456789012345\nA\n\nB", alignment: 0 }),
    }]);
    assert.match(card._status.textContent, /Submitted/);
  });

  it("keeps MQTT and invalid IEEE targets in preview mode while allowing copy", async () => {
    card.setConfig({ device_id: "b" });
    edit("1234567890123456\n");
    assert.equal(card._send.hidden, true);
    await card._send.onclick();
    navigator.clipboard = { writeText: mock.fn() };
    await card._copy.onclick();
    assert.deepEqual(navigator.clipboard.writeText.mock.calls[0].arguments, ["123456789012345\n6\n"]);
    card.hass = { ...hass, devices: { b: { ...zha, identifiers: [["zha", "bad"]] } } };
    await card._send.onclick();
    assert.equal(card._send.hidden, true);
    assert.equal(hass.callService.mock.callCount(), 0);
  });

  it("isolates drafts by user, preview and device and restores the raw input", async () => {
    edit("1234567890123456");
    card._left.onclick({ currentTarget: card._left });
    card.hass = { ...hass };
    assert.equal(card._input, input);
    card.setConfig({});
    assert.equal(input.value, "");
    edit("preview");
    assert.ok(storage.has(tag + ":alice:preview:lovelace"));
    card.setConfig({ device_id: "a" });
    assert.equal(input.value, "1234567890123456");
    assert.equal(card._left.getAttribute("aria-pressed"), "true");
    card.hass = { ...hass, user: { id: "bob" } };
    assert.equal(input.value, "");
    card.hass = { ...hass, user: null };
    assert.equal(input.disabled, true);
    card.hass = hass;
    edit("");
    assert.equal(storage.has(tag + ":alice:a"), false);
    await card._send.onclick();
    assert.equal(hass.callService.mock.callCount(), 0);
  });

  it("recovers from corrupt storage and masks stale drafts after failed deletion", () => {
    const key = tag + ":alice:a";
    storage.set(key, "{");
    card.connectedCallback();
    assert.match(card._draftState.textContent, /Unable/);
    storage.set(key, JSON.stringify({ text: "a", alignment: 2 }));
    card.connectedCallback();
    assert.equal(input.value, "");
    localStorage.setItem = localStorage.removeItem = () => { throw new Error("blocked"); };
    edit("local");
    card.connectedCallback();
    assert.equal(input.value, "local");
    assert.match(card._draftState.textContent, /Tab only/);
    edit("");
    storage.set(key, JSON.stringify({ text: "other tab", alignment: 1 }));
    card.connectedCallback();
    assert.equal(input.value, "");
    window.dispatchEvent(Object.assign(new Event("storage"), { key }));
    card.connectedCallback();
    assert.equal(input.value, "other tab");
  });

  it("blocks duplicate sends and ignores late results after switching target", async () => {
    const pending = Promise.withResolvers();
    hass.callService.mock.mockImplementationOnce(() => pending.promise);
    edit("draft");
    const sending = card._send.onclick();
    assert.equal(input.readOnly, true);
    await card._send.onclick();
    assert.equal(hass.callService.mock.callCount(), 1);
    card.setConfig({ device_id: "b" });
    pending.reject(new Error("timeout"));
    await sending;
    assert.equal(card._status.textContent, "");
    assert.equal(input.readOnly, false);
    card.setConfig({ device_id: "a" });
    hass.callService.mock.mockImplementationOnce(async () => { throw new Error("asleep"); });
    await card._send.onclick();
    assert.match(card._status.textContent, /Send failed/);
    assert.equal(card._send.disabled, false);
    await card._send.onclick();
    assert.match(card._status.textContent, /Submitted/);
  });

  it("restores the selection after fallback copy and reports clipboard denial", async () => {
    edit("1234567890123456");
    input.setSelectionRange(2, 7);
    const setData = mock.fn();
    document.execCommand = command => {
      input.oncopy({ clipboardData: { setData }, preventDefault() {} });
      return command === "copy";
    };
    await card._copy.onclick();
    assert.deepEqual(setData.mock.calls[0].arguments, ["text/plain", "123456789012345\n6"]);
    document.execCommand = () => false;
    await card._copy.onclick();
    assert.equal(input.oncopy, null);
    assert.deepEqual([input.selectionStart, input.selectionEnd], [2, 7]);
    assert.match(card._status.textContent, /Copy failed/);
    assert.equal(card._copy.disabled, false);
  });
});
