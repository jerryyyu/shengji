import { afterEach, describe, expect, it, vi } from "vitest";
import { LATER_KEY, LATER_MS, iosVersion, parseUpdate, putOff, putOffNow, updateAsk } from "./appUpdate";

const phone = (ios: string, app?: string) =>
  `Mozilla/5.0 (iPhone; CPU iPhone OS ${ios} like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148${app ? ` ShengjiApp/${app}` : ""}`;
const pad = (app: string) => `Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) ShengjiApp/${app}`;
const TO = { to: "1.0.8", ios: "15.0" };

afterEach(() => { vi.unstubAllGlobals(); localStorage.clear(); });

describe("whether the app is asked to update", () => {
  it("asks an older app, the ones that name no version among them", () => {
    for (const app of ["1.0.2", "1.0.4", "1.0.5", undefined]) expect(updateAsk(TO, true, phone("15_6", app))).toBe("ready");
    expect(updateAsk(TO, true, pad("1.0.5"))).toBe("ready");
  });

  it("asks nothing of that version, a newer one, the website, or while the server names none", () => {
    expect(updateAsk(TO, true, phone("26_0", "1.0.8"))).toBeNull();
    expect(updateAsk(TO, true, phone("26_0", "1.0.10"))).toBeNull();
    expect(updateAsk(TO, false, phone("15_6"))).toBeNull();
    expect(updateAsk(undefined, true, phone("15_6", "1.0.2"))).toBeNull();
  });

  it("asks nothing of a device that cannot install it, or may not", () => {
    const next = { to: "1.1.0", ios: "16.4", least: "1.0.9" };
    expect(updateAsk(next, true, phone("16_3_1", "1.0.2"))).toBeNull();
    expect(updateAsk(next, true, phone("16_4", "1.0.2"))).toBe("needed");
    // an iPad does not say which iOS it is on
    expect(updateAsk(next, true, pad("1.0.2"))).toBeNull();
  });

  it("holds only an app under the least version that works", () => {
    const held = { ...TO, least: "1.0.4" };
    expect(updateAsk(held, true, phone("15_6"))).toBe("needed");
    expect(updateAsk(held, true, phone("15_6", "1.0.2"))).toBe("needed");
    expect(updateAsk(held, true, phone("15_6", "1.0.4"))).toBe("ready");
  });

  it("reads the setting only when it is whole", () => {
    expect(parseUpdate({ to: "1.0.8", ios: "15.0", least: "1.0.2" })).toEqual({ to: "1.0.8", ios: "15.0", least: "1.0.2" });
    expect(parseUpdate({ to: "1.0.8", ios: "15.0", least: 3 })).toEqual(TO);
    for (const raw of [undefined, null, "1.0.8", {}, { to: "1.0.8" }, { to: "x", ios: "15.0" }]) expect(parseUpdate(raw)).toBeUndefined();
    expect([iosVersion(phone("15_6_1")), iosVersion(pad("1.0.5"))]).toEqual(["15.6", null]);
  });
});

describe("putting the row away", () => {
  it("lasts seven days", () => {
    expect(putOff(1000)).toBe(false);
    putOffNow(1000);
    expect(putOff(1000 + LATER_MS - 1)).toBe(true);
    expect(putOff(1000 + LATER_MS)).toBe(false);
  });

  it("does not outlast a clock set back, or need storage", () => {
    localStorage.setItem(LATER_KEY, "5000");
    expect(putOff(4000)).toBe(false);
    vi.stubGlobal("localStorage", { getItem() { throw new Error("blocked"); }, setItem() { throw new Error("blocked"); } });
    expect(putOff(4000)).toBe(false);
    expect(() => putOffNow(4000)).not.toThrow();
  });
});
