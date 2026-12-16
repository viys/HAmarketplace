import assert from "node:assert/strict";
import { before, describe, it } from "node:test";

before(() => {
  globalThis.HTMLElement ??= class HTMLElement {};
  globalThis.customElements ??= { get() { return undefined; }, define() {} };
  globalThis.CustomEvent ??= class CustomEvent {
    constructor(type, init = {}) {
      this.type = type;
      this.detail = init.detail;
    }
  };
  globalThis.window ??= globalThis;
  globalThis.window.customCards ??= [];
});

const {
  encode, decode, command, valveProfile, validateTarget, outletCount, reportKey, valveChoices,
} = await import("../sonoff/swv-schedule.js");

const plan = {
  slot: 0, enabled: 1, repeat: 3, days: 1, mask: 0b0011110, date: "2026-03-10",
  time: "07:30", mode: 0, total: 15, on: 2, off: 1, unit: 1, amount: 1, limit: 5,
};

describe("swv-schedule protocol helpers", () => {
  it("round-trips a weekday duration plan", () => {
    const bytes = encode(plan, Date.UTC(2026, 2, 10, 12));
    assert.equal(bytes.length, 28);
    assert.deepEqual(decode(bytes), {
      slot: 0, enabled: 1, repeat: 3, days: 1, mask: 0b0011110, date: "2026-03-10",
      time: "07:30", mode: 0, total: 15, on: 0, off: 0, unit: 1, amount: 0, limit: 0,
    });
  });

  it("encodes volume and intermittent modes", () => {
    const volume = encode({ ...plan, mode: 1, amount: 25, limit: 12, unit: 0 }, Date.UTC(2026, 2, 10));
    assert.equal(volume[8], 1);
    assert.equal(volume[19], 0);
    const intermittent = encode({ ...plan, mode: 2, total: 20, on: 5, off: 5 }, Date.UTC(2026, 2, 10));
    assert.equal(intermittent[8], 2);
    assert.throws(() => encode({ ...plan, mode: 2, total: 5, on: 4, off: 4 }, Date.UTC(2026, 2, 10)), /Water \+ pause/);
  });

  it("rejects invalid date and time inputs", () => {
    assert.throws(() => encode({ ...plan, date: "2026-02-30" }, Date.UTC(2026, 2, 10)), /Date/);
    assert.throws(() => encode({ ...plan, time: "24:00" }, Date.UTC(2026, 2, 10)), /Time/);
  });

  it("builds ZHA write and remove commands", () => {
    const ieee = "aa:bb:cc:dd:ee:ff:00:11";
    const write = command(ieee, 1, plan);
    assert.equal(write.command, 6);
    assert.equal(write.cluster_id, 0xfc11);
    assert.ok(Array.isArray(write.params.payload));
    const remove = command(ieee, 2, { slot: 3 }, true);
    assert.equal(remove.command, 7);
    assert.deepEqual(remove.params, { index: 3 });
    assert.throws(() => command("bad", 1, plan), /IEEE/);
  });

  it("resolves valve profiles and outlet counts", () => {
    assert.deepEqual(valveProfile("swv-zf2e"), { outlets: 2, volume: true });
    assert.deepEqual(valveProfile("SWV-ZNE"), { outlets: 1, volume: false });
    assert.equal(valveProfile("other"), undefined);
    assert.equal(outletCount("SWV-ZF2U"), 2);
    assert.equal(outletCount("SWV-ZFU"), 1);
    assert.equal(outletCount("SWV-ZN2X"), 2);
    assert.equal(outletCount("unknown"), 1);
  });

  it("validates endpoint and volume capability", () => {
    const dual = valveProfile("SWV-ZF2");
    validateTarget(dual, 2);
    assert.throws(() => validateTarget(dual, 3), /Endpoint/);
    const noVolume = valveProfile("SWV-ZNE");
    assert.throws(() => validateTarget(noVolume, 1, { mode: 1 }), /duration or intermittent/);
    validateTarget(noVolume, 1, { mode: 0 });
  });

  it("builds report keys and filters ZHA SWV choices", () => {
    assert.equal(reportKey(1, 4), "1:4");
    const devices = [
      {
        name: "Backyard", model: "SWV-ZFE", manufacturer: "SONOFF",
        identifiers: [["zha", "AA:BB:CC:DD:EE:FF:00:11"]],
      },
      {
        name: "Skip", model: "SWV-ZFE", manufacturer: "OTHER",
        identifiers: [["zha", "11:22:33:44:55:66:77:88"]],
      },
      {
        name_by_user: "Front", model: "SWV-ZF2", manufacturer: "sonoff",
        identifiers: [["zha", "22:33:44:55:66:77:88:99"], ["mqtt", "x"]],
      },
    ];
    assert.deepEqual(valveChoices(devices), [
      { ieee: "aa:bb:cc:dd:ee:ff:00:11", name: "Backyard", model: "SWV-ZFE" },
      { ieee: "22:33:44:55:66:77:88:99", name: "Front", model: "SWV-ZF2" },
    ]);
  });
});
