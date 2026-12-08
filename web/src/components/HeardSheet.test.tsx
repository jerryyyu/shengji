import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { HEARD_KEY, closeHeard, heardAsked, heardDue, openHeard, type HeardFacts } from "../heardFrom";
import { setLanguageChoice } from "../i18n";
import { Telemetry, telemetry } from "../telemetry";
import { PLAYED_KEY } from "../telemetryStamps";
import HeardSheet, { HEARD_DELAY_MS, HeardAsk } from "./HeardSheet";

const DUE: HeardFacts = { online: true, automated: false, session: "1", played: true, calm: true, accountRounds: null };

let host: HTMLDivElement;
let root: ReturnType<typeof createRoot>;

beforeEach(() => {
  localStorage.removeItem(HEARD_KEY);
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
});

afterEach(() => {
  act(() => root.unmount());
  host.remove();
  closeHeard();
  vi.restoreAllMocks();
  vi.useRealTimers();
  setLanguageChoice("system");
});

describe("when the ask is due", () => {
  it("is due once, for a new device's first session after a round was started, on a calm Play tab", () => {
    expect(heardDue(DUE)).toBe(true);
    for (const off of [{ online: false }, { automated: true }, { session: "2" }, { session: null },
      { played: false }, { calm: false }, { accountRounds: 11 }] as Partial<HeardFacts>[]) {
      expect(heardDue({ ...DUE, ...off }), JSON.stringify(off)).toBe(false);
    }
    expect(heardDue({ ...DUE, accountRounds: 3 })).toBe(true);
  });

  it("is never due again once it has shown, answered or not", () => {
    openHeard();
    expect(heardAsked()).toBe(true);
    closeHeard();
    expect(heardDue(DUE)).toBe(false);
  });
});

describe("the ask", () => {
  const options = () => [...document.querySelectorAll<HTMLButtonElement>(".heard-option")];

  const inApp = (on: boolean) => {
    const w = window as unknown as { Capacitor?: { isNativePlatform: () => boolean } };
    if (on) w.Capacitor = { isNativePlatform: () => true };
    else delete w.Capacitor;
  };
  afterEach(() => inApp(false));

  it("lists the app's five answers and Skip under one question, in English and Chinese", () => {
    inApp(true);
    act(() => root.render(<HeardSheet />));
    const dialog = document.querySelector("dialog.heard-sheet")!;
    expect(dialog.getAttribute("aria-modal")).toBe("true");
    expect(dialog.querySelector("h2")!.textContent).toBe("How did you hear about us?");
    expect(options().map((b) => b.dataset.source)).toEqual(["red", "tiktok", "app_store", "friend", "other"]);
    expect(options().map((b) => b.textContent)).toEqual(["小红书 RED", "TikTok", "App Store search", "A friend", "Other"]);
    expect(dialog.querySelector(".heard-skip")!.textContent).toBe("Skip");
    // bare labels: nothing but the question, the answers and Skip
    expect(dialog.querySelectorAll("p, small").length).toBe(0);
    act(() => setLanguageChoice("zh-Hans"));
    expect(dialog.querySelector("h2")!.textContent).toBe("你是怎么知道我们的？");
    expect(options().map((b) => b.textContent)).toEqual(["小红书", "TikTok", "App Store 搜索", "朋友", "其他"]);
    act(() => setLanguageChoice("zh-Hant"));
    expect(options().map((b) => b.textContent)).toEqual(["小紅書", "TikTok", "App Store 搜尋", "朋友", "其他"]);
  });

  it("asks the website about web search under its own key, in every language", () => {
    act(() => root.render(<HeardSheet />));
    expect(options().map((b) => b.dataset.source)).toEqual(["red", "tiktok", "web_search", "friend", "other"]);
    expect(options().map((b) => b.textContent)).toEqual(["小红书 RED", "TikTok", "Google / web search", "A friend", "Other"]);
    act(() => setLanguageChoice("zh-Hans"));
    expect(options()[2].textContent).toBe("Google / 网页搜索");
    act(() => setLanguageChoice("zh-Hant"));
    expect(options()[2].textContent).toBe("Google / 網頁搜尋");
  });

  it("sends the website's web search answer as its own key", () => {
    const heard = vi.spyOn(telemetry, "heard").mockImplementation(() => {});
    act(() => root.render(<HeardAsk calm={false} />));
    act(() => openHeard());
    act(() => { document.querySelector<HTMLButtonElement>(".heard-option[data-source=web_search]")!.click(); });
    expect(heard.mock.calls).toEqual([["web_search"]]);
  });

  it("sends one tap's answer once and closes", () => {
    const heard = vi.spyOn(telemetry, "heard").mockImplementation(() => {});
    act(() => root.render(<HeardAsk calm={false} />));
    act(() => openHeard());
    act(() => { options()[1].click(); });
    act(() => { options()[0]?.click(); });
    expect(heard.mock.calls).toEqual([["tiktok"]]);
    expect(document.querySelector("dialog.heard-sheet")).toBeNull();
  });

  it("says once that it was shown, apart from the answer", () => {
    const shown = vi.spyOn(telemetry, "heardShown").mockImplementation(() => {});
    const heard = vi.spyOn(telemetry, "heard").mockImplementation(() => {});
    act(() => root.render(<HeardAsk calm={false} />));
    expect(shown).not.toHaveBeenCalled();
    act(() => openHeard());
    expect(shown).toHaveBeenCalledTimes(1);
    act(() => { options()[0].click(); });
    expect(shown).toHaveBeenCalledTimes(1);
    expect(heard.mock.calls).toEqual([["red"]]);
  });

  it("counts Skip, Escape and a tap on the scrim as a skip", () => {
    const heard = vi.spyOn(telemetry, "heard").mockImplementation(() => {});
    act(() => root.render(<HeardAsk calm={false} />));
    act(() => openHeard());
    act(() => { document.querySelector<HTMLButtonElement>(".heard-skip")!.click(); });
    act(() => openHeard());
    act(() => { document.querySelector("dialog.heard-sheet")!.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true })); });
    act(() => openHeard());
    act(() => { document.querySelector<HTMLDialogElement>("dialog.heard-sheet")!.click(); });
    expect(heard.mock.calls).toEqual([["skip"], ["skip"], ["skip"]]);
  });
});

describe("its moment", () => {
  beforeEach(() => {
    localStorage.setItem(PLAYED_KEY, "1");
    vi.spyOn(telemetry, "enabledNow").mockReturnValue(true);
    vi.spyOn(telemetry.stamps, "sessionN").mockReturnValue("1");
    vi.useFakeTimers();
  });
  afterEach(() => localStorage.removeItem(PLAYED_KEY));

  it("rises over a calm Play tab after its delay, and only once", () => {
    act(() => root.render(<HeardAsk calm />));
    expect(document.querySelector("dialog.heard-sheet")).toBeNull();
    act(() => { vi.advanceTimersByTime(HEARD_DELAY_MS); });
    expect(document.querySelector("dialog.heard-sheet")).not.toBeNull();
    expect(localStorage.getItem(HEARD_KEY)).toBe("1");
    act(() => closeHeard());
    act(() => root.render(<HeardAsk calm={false} />));
    act(() => root.render(<HeardAsk calm />));
    act(() => { vi.advanceTimersByTime(HEARD_DELAY_MS * 2); });
    expect(document.querySelector("dialog.heard-sheet")).toBeNull();
  });

  it("waits while the tab is not calm, and does not rise over another sheet", () => {
    act(() => root.render(<HeardAsk calm={false} />));
    act(() => { vi.advanceTimersByTime(HEARD_DELAY_MS * 2); });
    expect(document.querySelector("dialog.heard-sheet")).toBeNull();
    const other = document.createElement("div");
    other.setAttribute("aria-modal", "true");
    document.body.appendChild(other);
    act(() => root.render(<HeardAsk calm />));
    act(() => { vi.advanceTimersByTime(HEARD_DELAY_MS); });
    expect(document.querySelector("dialog.heard-sheet")).toBeNull();
    expect(localStorage.getItem(HEARD_KEY)).toBeNull();
    other.remove();
  });

  it("rises once a sheet that was open through its delay closes, with Play unchanged", async () => {
    const other = document.createElement("div");
    other.setAttribute("aria-modal", "true");
    document.body.appendChild(other);
    act(() => root.render(<HeardAsk calm />));
    act(() => { vi.advanceTimersByTime(HEARD_DELAY_MS * 2); });
    expect(document.querySelector("dialog.heard-sheet")).toBeNull();
    other.remove();
    await act(async () => { await Promise.resolve(); });
    act(() => { vi.advanceTimersByTime(HEARD_DELAY_MS); });
    expect(document.querySelector("dialog.heard-sheet")).not.toBeNull();
  });

  it("waits again when a sheet opens during its delay", async () => {
    act(() => root.render(<HeardAsk calm />));
    act(() => { vi.advanceTimersByTime(HEARD_DELAY_MS / 2); });
    const other = document.createElement("div");
    other.setAttribute("aria-modal", "true");
    document.body.appendChild(other);
    await act(async () => { await Promise.resolve(); });
    act(() => { vi.advanceTimersByTime(HEARD_DELAY_MS * 2); });
    expect(document.querySelector("dialog.heard-sheet")).toBeNull();
    other.remove();
    await act(async () => { await Promise.resolve(); });
    act(() => { vi.advanceTimersByTime(HEARD_DELAY_MS); });
    expect(document.querySelector("dialog.heard-sheet")).not.toBeNull();
  });

  it("never asks a device that has not started a round", () => {
    localStorage.removeItem(PLAYED_KEY);
    act(() => root.render(<HeardAsk calm />));
    act(() => { vi.advanceTimersByTime(HEARD_DELAY_MS); });
    expect(document.querySelector("dialog.heard-sheet")).toBeNull();
  });
});

describe("the answer on the wire", () => {
  it("goes out at once as one heard event with its enum", () => {
    const sent: unknown[] = [];
    const tel = new Telemetry((m) => { sent.push(m); return true; }, true);
    tel.heard("friend");
    expect(sent).toHaveLength(1);
    const events = (sent[0] as { events: { e: string; source?: string }[] }).events;
    expect(events.map(({ e, source }) => ({ e, source }))).toEqual([{ e: "heard", source: "friend" }]);
  });

  it("says the ask was shown at once, as a bare heard_shown event", () => {
    const sent: unknown[] = [];
    const tel = new Telemetry((m) => { sent.push(m); return true; }, true);
    tel.heardShown();
    expect(sent).toHaveLength(1);
    const events = (sent[0] as { events: Record<string, unknown>[] }).events;
    expect(events.map((ev) => Object.keys(ev).sort())).toEqual([["e", "t"]]);
    expect(events[0].e).toBe("heard_shown");
  });
});

describe("its first focus", () => {
  it("is on Skip, so no answer starts out marked", () => {
    act(() => root.render(<HeardSheet />));
    expect(document.activeElement?.className).toBe("heard-skip");
  });
});
