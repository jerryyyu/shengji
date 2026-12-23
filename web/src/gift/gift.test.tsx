// Winter Pines' gift: when it shows, that it shows once, where its button
// goes, and the early look for an account the server names.
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { auth } from "../auth";
import type { AuthUser } from "../auth";
import CollectionPage from "../components/CollectionPage";
import { closeHeard, openHeard } from "../heardFrom";
import { setLanguageChoice } from "../i18n";
import { reviewPrompt } from "../reviewPrompt";
import { GIFT_DELAY_MS, GiftAsk } from "./GiftAsk";
import { closeGift, forgetVisit, noteFinished } from "./moment";

vi.mock("../ws", () => ({ conn: { onlineTransportId: null, reconnect: () => {}, send: () => true } }));

const WINTER = "com.jerryyu.shengji.board.winter";
const given = (over: Partial<AuthUser> = {}): AuthUser => ({
  name: "Ann", email: "ann@x", picture: null, display_name: null, name_shown: "Ann", look: "bun/plain", products: [WINTER], gifts: [WINTER],
  board: "classic", gift_waiting: "parlour", features: { collection: true, store: true, boards: true }, ...over });

let host: HTMLDivElement;
let root: ReturnType<typeof createRoot>;
let told: number;
let reachable: boolean;
let drawable: boolean;
let server: AuthUser;

const start = (u: AuthUser | null) => { if (u) { server = u; auth.signedIn(u); } else auth.state = { status: "out", clientId: "cid", user: null, boards: true }; };
const wait = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });
const draw = (calm: boolean) => act(async () => { root.render(<GiftAsk calm={calm} />); });
/** A round played to its end at an online table, then back on a calm Play tab for the ask's delay. */
async function back() {
  await draw(false);
  noteFinished();
  await draw(true);
  await wait(GIFT_DELAY_MS + 50);
  await vi.dynamicImportSettled();
  await wait(50);
}
const sheet = () => document.querySelector("dialog");

beforeEach(async () => {
  await import("./GiftSheet");
  drawable = true;
  HTMLImageElement.prototype.decode = async () => { if (!drawable) throw new Error("no picture"); };
  vi.useFakeTimers();
  localStorage.clear();
  told = 0;
  reachable = true;
  globalThis.fetch = vi.fn(async (url: string) => {
    if (url === "/api/store/gift-seen") {
      told++;
      if (!reachable) throw new TypeError("offline");
      const { gift_waiting: _seen, ...rest } = server;
      server = rest;
    }
    return { status: 200, json: async () => server } as Response;
  }) as unknown as typeof fetch;
  host = document.body.appendChild(document.createElement("div"));
  root = createRoot(host);
});
afterEach(() => {
  act(() => { root.unmount(); closeHeard(); });
  forgetVisit();
  host.remove();
  window.history.replaceState(null, "", "/");
  vi.restoreAllMocks();
  vi.useRealTimers();
});

describe("when the gift shows", () => {
  it("shows after a round played, on a calm Play tab, and tells the server at once", async () => {
    start(given());
    await draw(true);
    await wait(GIFT_DELAY_MS * 3);
    expect(sheet()).toBeNull();                    // nothing played in this visit
    await back();
    expect(sheet()).not.toBeNull();
    expect(told).toBe(1);
    expect(auth.state.user?.gift_waiting).toBeUndefined();
    act(() => closeGift());
    await back();
    expect(sheet()).toBeNull();
  });

  it("never shows to a player with none waiting, or a guest", async () => {
    for (const u of [given({ gift_waiting: undefined as unknown as string }), null]) {
      start(u);
      await back();
      expect(sheet()).toBeNull();
    }
    expect(told).toBe(0);
  });

  it("waits out another sheet, and gives way to the install-source ask and the rating ask", async () => {
    start(given());
    const other = document.body.appendChild(document.createElement("div"));
    other.setAttribute("aria-modal", "true");
    await back();
    expect(sheet()).toBeNull();
    await act(async () => { other.remove(); });
    await wait(GIFT_DELAY_MS + 50);
    expect(sheet()).not.toBeNull();
    act(() => closeGift());

    start(given({ email: "bo@x", name: "Bo" }));
    await draw(false);
    noteFinished();
    act(() => openHeard());                        // the other ask took the moment
    await draw(true);
    act(() => closeHeard());
    await wait(GIFT_DELAY_MS * 2);
    expect(sheet()).toBeNull();
    vi.spyOn(reviewPrompt, "requestedThisPage").mockReturnValue(true);
    await back();
    expect(sheet()).toBeNull();
    vi.restoreAllMocks();
  });

  it("not without its pictures, nor spent for them: it waits for the next moment", async () => {
    start(given());
    drawable = false;
    await back();
    expect(sheet()).toBeNull();
    expect(told).toBe(0);
    drawable = true;
    await back();
    expect(sheet()).not.toBeNull();
  });

  it("not once another device has shown it since this page read the account", async () => {
    start(given());
    server = given({ gift_waiting: undefined as unknown as string });
    await back();
    expect(sheet()).toBeNull();
    expect(told).toBe(0);
  });

  it("not once Play stopped being calm", async () => {
    start(given());
    await draw(false);
    noteFinished();
    await draw(true);
    await wait(GIFT_DELAY_MS - 100);
    await draw(false);
    await wait(GIFT_DELAY_MS * 2);
    expect(sheet()).toBeNull();
  });

  it("shown while the server could not be reached, it is not shown again here, and the server is told later", async () => {
    start(given());
    reachable = false;
    await back();
    expect(sheet()).not.toBeNull();
    act(() => closeGift());
    await act(async () => { root.unmount(); });
    root = createRoot(host);
    forgetVisit();
    reachable = true;
    start(given());                                 // the next visit: the server still says one waits
    await back();
    expect(sheet()).toBeNull();
    expect(told).toBe(2);
    expect(auth.state.user?.gift_waiting).toBeUndefined();
  });
});

describe("whose gift it is", () => {
  const kim = (over: Partial<AuthUser> = {}) => {
    const { gift_waiting: _none, ...rest } = given({ name: "Kim", name_shown: "Kim", email: "kim@x", products: [], gifts: [], ...over });
    return rest;
  };

  it("is not shown to a viewer who signed in while its pictures were loading", async () => {
    let arrive = () => {};
    HTMLImageElement.prototype.decode = () => new Promise<void>((r) => { const was = arrive; arrive = () => { was(); r(); }; });
    start(given());
    await back();
    expect(sheet()).toBeNull();
    await act(async () => { start(kim()); });
    await act(async () => { arrive(); });
    await wait(50);
    expect(sheet()).toBeNull();
    // nor kept for them by the round the last viewer played, even with a gift of their own
    await act(async () => { start(kim({ gift_waiting: "parlour" }) as AuthUser); server = given({ ...kim(), gift_waiting: "parlour" }); });
    await wait(GIFT_DELAY_MS * 2);
    expect(sheet()).toBeNull();
    expect(told).toBe(0);
  });

  it("goes at once when another viewer signs in, or this one signs out", async () => {
    for (const leave of [() => start(kim()), () => { auth.signedIn(kim()); start(null); }]) {
      forgetVisit();
      start(given());
      await back();
      expect(document.querySelector(".gift-dear")!.textContent).toBe("Dear Ann,");
      await act(async () => leave());
      expect(sheet()).toBeNull();
    }
  });

  it("stays open to the same viewer, by name, when the server's answer says none waits", async () => {
    start(given());
    await back();
    expect(auth.state.user?.gift_waiting).toBeUndefined();
    await act(async () => { auth.updated({ ...auth.state.user!, name_shown: "Ann" }); });
    expect(document.querySelector(".gift-dear")!.textContent).toBe("Dear Ann,");
  });
});

describe("the gift", () => {
  it("is a letter to the player by the name they are shown under, as text, in each language", async () => {
    for (const [lang, name, dear, team] of [["en", "<b>Bartholomew</b>7", "Dear <b>Bartholomew</b>7,", "The Sheng Ji team"],
      ["zh-Hans", "江南第一拖拉机手小王爱打升级到天亮啊啊", "江南第一拖拉机手小王爱打升级到天亮啊啊，你好！", "升级团队"], ["zh-Hant", "小王", "小王，你好！", "升級團隊"]] as const) {
      setLanguageChoice(lang);
      forgetVisit();
      start(given({ name_shown: name, email: `${lang}@x` }));
      await back();
      expect(document.querySelector(".gift-dear")!.textContent).toBe(dear);
      expect(document.querySelector(".gift-dear")!.children).toHaveLength(0);
      expect(document.querySelector(".gift-team")!.textContent).toBe(team);
      act(() => closeGift());
    }
    setLanguageChoice("system");
  });

  const button = (name: string) => [...document.querySelectorAll("button")].find((b) => b.textContent?.startsWith(name));

  it("opens, then goes to the Collection's Tables with Winter Pines selected and not in use", async () => {
    start(given());
    await back();
    await act(async () => { button("Open")!.click(); });
    await act(async () => { button("See it in Collection")!.click(); });
    expect(sheet()).toBeNull();
    expect(window.location.hash).toBe("#/collection/parlour");
    vi.useRealTimers();
    await act(async () => { root.render(<CollectionPage />); });
    await vi.waitFor(async () => {
      await act(async () => { await new Promise((r) => setTimeout(r, 5)); });
      expect(document.querySelector(".coll-tile.selected .coll-tile-name")?.textContent).toBe("Winter Pines");
    });
    expect(window.location.hash).toBe("#/collection");
    expect(document.querySelector(".coll-use")?.textContent).toBe("Use");
    expect(server.board).toBe("classic");
  });

  it("plays again on three taps of the board's tile, only for an account the server names, and tells nobody", async () => {
    vi.useRealTimers();
    for (const named of [false, true]) {
      start(given({ gift_waiting: undefined as unknown as string, ...(named ? { gift_preview: "parlour" } : {}) }));
      window.history.replaceState(null, "", "/#/collection/parlour");
      await act(async () => { root.render(<><CollectionPage key={String(named)} /><GiftAsk calm={false} /></>); });
      await vi.waitFor(async () => {
        await act(async () => { await new Promise((r) => setTimeout(r, 5)); });
        expect(button("Winter Pines") ?? [...document.querySelectorAll(".coll-tile-name")].find((n) => n.textContent === "Winter Pines")).toBeTruthy();
      });
      const tile = [...document.querySelectorAll<HTMLButtonElement>(".coll-tile")].find((b) => b.textContent?.includes("Winter Pines"))!;
      for (let n = 0; n < 3; n++) await act(async () => { tile.click(); });
      await act(async () => { await new Promise((r) => setTimeout(r, 20)); });
      expect(sheet() !== null).toBe(named);
    }
    expect(told).toBe(0);
  });
});
