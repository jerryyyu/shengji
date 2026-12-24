// The app's own account as a buyer (`device_buy`): Buy with no sign-in, the
// account made by the tap when there is none, one quiet line after it, and
// the way to the account that has the purchases.
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { auth, identityTurn } from "../auth";
import type { AuthUser } from "../auth";
import { COMPANIONS, COMPANION_PRODUCTS } from "../companion/look";
import type { CompanionKind } from "../companion/look";
import CollectionPage from "../components/CollectionPage";
import { INTENT_MS, resetDeviceAccountForTests } from "../deviceAccount";
import { guestName } from "../guestName";
import { setLanguageChoice } from "../i18n";
import { telemetry } from "../telemetry";
import { RETRY_FIRST_MS, forgetDeliveries } from "./shop";

/** The socket: none, or (`socket.id` set) one that a sign-in replaces and that opens when told. */
const socket = vi.hoisted(() => ({ id: null as string | null, listeners: new Set<(s: string) => void>() }));
vi.mock("../ws", async (real) => ({ ...await real<typeof import("../ws")>(),
  conn: { get onlineTransportId() { return socket.id; }, reconnect: () => {}, send: () => true,
          subscribeStatus: (f: (s: string) => void) => { socket.listeners.add(f); return () => { socket.listeners.delete(f); }; } } }));
const opens = () => act(async () => { for (const f of [...socket.listeners]) f("open"); await new Promise((r) => setTimeout(r, 5)); });

// the sweeps draw the page once a step
vi.setConfig({ testTimeout: 60_000 });

const PANDA = "com.jerryyu.shengji.companion.panda";
const KOI = "com.jerryyu.shengji.board.koi";
const TOKEN = "22222222-2222-4222-8222-222222222222";
const looksFor = (owned: readonly string[]) => (Object.keys(COMPANION_PRODUCTS) as CompanionKind[]).flatMap((k) => COMPANIONS[k].map((c) => (
  { id: `${k}/${c}`, unlocked: owned.includes(COMPANION_PRODUCTS[k] ?? ""), needs: null, product: COMPANION_PRODUCTS[k] ?? null })));
const account = (over: Partial<AuthUser> = {}): AuthUser => {
  const products = over.products ?? [];
  return { name: "Quiet Spades", email: "", picture: null, display_name: null, name_shown: "Quiet Spades", look: "bun/plain",
    linked: false, board: "classic", boards_soon: [], store_token: TOKEN, features: { collection: true, store: true, boards: true },
    ...over, products, looks: looksFor(products) };
};
const LINKED: Partial<AuthUser> = { name: "Ann", email: "ann@x", name_shown: "Ann", linked: true };

let host: HTMLDivElement;
let root: ReturnType<typeof createRoot>;
let config: Record<string, unknown>;
/** The account the session cookie names, if any. */
let me: AuthUser | null;
let device: () => Promise<Response>;
let verify: (body: Record<string, unknown>) => Response;
let asked: { call: string; body: Record<string, unknown> }[];
const grant = (product: string) => {
  me = account({ ...me, products: [...me?.products ?? [], product] });
  return Response.json(me);
};
const refuse = (detail: string) => Response.json({ detail }, { status: 409 });
/** A transaction whose signed text names its product, as `verify` reads it. */
const sold = (product: string, transactionId = "7") => ({ jws: `x.${product}.x`, productId: product, transactionId });
const plugin = {
  products: async ({ ids }: { ids: string[] }) => ({ products: ids.map((id) => ({ id, displayName: id, displayPrice: "$3.99" })) }),
  purchase: vi.fn(async ({ id }: { id: string; appAccountToken?: string }): Promise<unknown> => ({ status: "purchased", ...sold(id) })),
  storefront: async () => ({ countryCode: "USA" }), pending: vi.fn(async (): Promise<unknown> => ({ transactions: [] })),
  addListener: async () => ({ remove: () => {} }), finish: vi.fn(async () => ({ finished: true })),
  restore: vi.fn(async (): Promise<unknown> => ({ transactions: [] })),
};
let secret: string | null;
const settle = () => act(async () => { await new Promise((r) => setTimeout(r, 5)); });
const calls = (what: string) => asked.filter((a) => a.call === what);
const draw = async () => {
  await auth.init();
  await act(async () => { root.render(<CollectionPage />); });
  await settle();
};
const press = async (text: string) => {
  const found = [...host.querySelectorAll("button")].find((b) => (b.querySelector(".coll-tile-name") ?? b).textContent === text);
  expect(found, text).toBeDefined();
  await act(async () => { found?.click(); });
  await settle();
};
const button = () => host.querySelector(".coll-use")?.textContent;
const line = () => host.querySelector(".coll-status")?.textContent ?? "";
const restoreLine = () => host.querySelector(".coll-grid-status");
const keep = () => host.querySelector(".coll-keep")?.textContent ?? null;
const sheet = () => guestName.getSnapshot();
const KEEP = "Sign in to keep it";
const HELD = "Sign in to the account that has your purchases.";

beforeEach(() => {
  socket.id = null;
  socket.listeners.clear();
  auth.reset();
  resetDeviceAccountForTests();
  forgetDeliveries();
  telemetry.reset();
  guestName.reset();
  guestName.getSnapshot();
  vi.clearAllMocks();
  plugin.restore.mockResolvedValue({ transactions: [] });
  plugin.pending.mockResolvedValue({ transactions: [] });
  secret = null;
  asked = [];
  me = null;
  config = { google_client_id: "cid", collection: true, store: true, boards: true, device_accounts: true, device_use: true, device_buy: true };
  device = async () => { me = account(); return Response.json({ token: "secret-made", user: me }); };
  verify = (body) => grant(String(body.jws).slice(2, -2));
  vi.stubGlobal("Capacitor", {
    isNativePlatform: () => true, getPlatform: () => "ios", isPluginAvailable: (n: string) => ["ShengjiKeychain", "ShengjiStore"].includes(n),
    registerPlugin: (n: string) => (n === "ShengjiStore" ? plugin : {
      get: async () => ({ value: secret }), set: async (o: { value: string }) => { secret = o.value; }, remove: async () => { secret = null; } }) });
  vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
    const call = `${init?.method ?? "GET"} ${url}`;
    const body = init?.body ? JSON.parse(String(init.body)) : {};
    asked.push({ call, body });
    if (url === "/api/auth/config") return Response.json(config);
    if (url === "/api/auth/device") return device();
    if (url === "/api/store/verify") return verify(body);
    return me ? Response.json(me) : new Response("{}", { status: 401 });
  });
  host = document.body.appendChild(document.createElement("div"));
  root = createRoot(host);
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  setLanguageChoice("system");
});

describe("the app's own account", () => {
  beforeEach(() => { me = account(); });

  it("buys with Apple's price on the button, and is told once, under Use, to sign in to keep it", async () => {
    await draw();
    await press("Baby Panda");
    expect([button(), host.querySelector(".store-price")]).toEqual(["Buy $3.99", null]);
    await press("Buy $3.99");
    expect(plugin.purchase).toHaveBeenCalledExactlyOnceWith({ id: PANDA, appAccountToken: TOKEN });
    expect(plugin.finish).toHaveBeenCalledOnce();
    expect([button(), keep()]).toEqual(["Use", KEEP]);
    expect(sheet().editing).toBe(false);                  // no popup
    await press("Bun");
    expect(keep()).toBeNull();
    await press("Baby Panda");
    expect(keep()).toBe(KEEP);
    await press(KEEP);
    expect(sheet()).toMatchObject({ editing: true, toSignIn: true });
    expect(telemetry.pending().filter((e) => e.e === "tap" && e.id === "signin_open"))
      .toEqual([expect.objectContaining({ id: "signin_open", from: "shop" })]);   // no word of ours says that this connection bought
  });

  it("the line is gone once signed in, and on the next visit", async () => {
    await draw();
    await press("Baby Panda");
    await press("Buy $3.99");
    act(() => root.unmount());
    root = createRoot(host);
    await act(async () => { root.render(<CollectionPage />); });
    await settle();
    await press("Baby Panda");
    expect([button(), keep()]).toEqual(["Use", null]);
    await press("Lucky Cat");
    await press("Buy $3.99");
    expect(keep()).toBe(KEEP);
    const signedIn = account({ ...me, ...LINKED });
    me = signedIn;
    await act(async () => { auth.signedIn(signedIn); });
    await settle();
    expect([button(), keep()]).toEqual(["Use", null]);
  });

  it("buys a table the same way", async () => {
    await draw();
    await press("Tables");
    await vi.waitFor(async () => { await settle(); expect(host.querySelector(".board-stage")).not.toBeNull(); }, 20_000);
    await press("Koi Garden");
    await press("Buy $3.99");
    expect(plugin.purchase).toHaveBeenCalledExactlyOnceWith({ id: KOI, appAccountToken: TOKEN });
    expect([button(), keep()]).toEqual(["Use", KEEP]);
  });

  it("one approved while away is handed over by itself, and says the line too", async () => {
    plugin.pending.mockResolvedValueOnce({ transactions: [sold(PANDA, "8")] });
    await draw();
    expect(calls("POST /api/store/verify")).toHaveLength(1);
    expect(plugin.finish).toHaveBeenCalledExactlyOnceWith({ transactionId: "8" });
    await press("Baby Panda");
    expect([button(), keep()]).toEqual(["Use", KEEP]);
  });

  it("a purchase another account has: one sentence that opens the sign-in sheet, and no Buy", async () => {
    verify = () => refuse("held_by_other");
    await draw();
    await press("Baby Panda");
    await press("Buy $3.99");
    expect([line(), button(), keep()]).toEqual([HELD, undefined, null]);
    await press(HELD);
    expect(sheet()).toMatchObject({ editing: true, toSignIn: true });
  });

  it("Restore says so the same way, and restores with no sign-in", async () => {
    plugin.restore.mockResolvedValue({ transactions: [sold(PANDA)] });
    verify = () => refuse("held_by_other");
    await draw();
    await press("Restore purchases");
    expect(restoreLine()?.querySelector("button")?.textContent).toBe(HELD);
    verify = () => grant(PANDA);
    await press("Restore purchases");
    expect(restoreLine()?.textContent).toBe("Purchases restored.");
    expect(sheet().editing).toBe(false);
  });

  it("the server's switch turned off while the page is open: the refusal opens the sign-in sheet and nothing is finished", async () => {
    verify = () => refuse("sign_in_required");
    await draw();
    await press("Baby Panda");
    await press("Buy $3.99");
    expect(sheet().editing).toBe(true);
    expect(plugin.finish).not.toHaveBeenCalled();
  });

  it.each([
    ["zh-Hans", ["熊猫宝宝", "购买 $3.99", "登录，换手机也在", "请登录已有这些购买的账号。"]],
    ["zh-Hant", ["熊貓寶寶", "購買 $3.99", "登入後，換手機也還在", "請登入已有這些購買項目的帳號。"]],
  ] as const)("reads in %s", async (language, [panda, buy, said, held]) => {
    setLanguageChoice(language);
    await draw();
    await press(panda);
    await press(buy);
    expect(keep()).toBe(said);
    verify = () => refuse("held_by_other");
    plugin.restore.mockResolvedValueOnce({ transactions: [sold(PANDA)] });
    await press(host.querySelector(".coll-restore")?.textContent ?? "");
    expect(restoreLine()?.textContent).toBe(held);
  });
});

describe("the app's own account whose first answer has no payer token", () => {
  const { store_token: _none, ...bare } = account();
  /** `/api/me` answers without the token, or with `failed`, until told. */
  let whole: boolean;
  let failed: number | null;
  beforeEach(() => {
    whole = false;
    failed = null;
    me = bare;
    const answered = globalThis.fetch;
    let first = true;
    vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
      if (url !== "/api/me" || first) { first = first && url !== "/api/me"; return answered(url, init); }
      if (failed) return new Response("{}", { status: failed });
      if (whole) me = account(me ?? {});
      return answered(url, init);
    });
  });

  it("is read again, and buys once the token is here", async () => {
    whole = true;
    await draw();
    await press("Baby Panda");
    expect(button()).toBe("Buy $3.99");
    await press("Buy $3.99");
    expect(plugin.purchase).toHaveBeenCalledExactlyOnceWith({ id: PANDA, appAccountToken: TOKEN });
    expect([button(), keep(), sheet().editing]).toEqual(["Use", KEEP, false]);
  });

  it("while it cannot be read, keeps Buy shut and asks again; it is never sent to sign in", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    failed = 503;
    await draw();
    await press("Baby Panda");
    const buy = () => host.querySelector<HTMLButtonElement>(".coll-use");
    expect([buy()?.textContent, buy()?.disabled]).toEqual(["Buy $3.99", true]);
    await press("Buy $3.99");
    expect(plugin.purchase).not.toHaveBeenCalled();
    failed = null;
    whole = true;
    await act(async () => { await vi.advanceTimersByTimeAsync(8000); });
    expect([buy()?.textContent, buy()?.disabled]).toEqual(["Buy $3.99", false]);
    await press("Buy $3.99");
    expect(plugin.purchase).toHaveBeenCalledExactlyOnceWith({ id: PANDA, appAccountToken: TOKEN });
  });

  it("a token that comes only on a later read brings Buy back by itself", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    await draw();
    await press("Baby Panda");
    expect(button()).toBe("Sign in to buy");              // read twice by now, and none
    whole = true;
    await act(async () => { await vi.advanceTimersByTimeAsync(8000); });
    expect(button()).toBe("Buy $3.99");
    await press("Buy $3.99");
    expect(plugin.purchase).toHaveBeenCalledExactlyOnceWith({ id: PANDA, appAccountToken: TOKEN });
  });

  it("read again and still without one, the server does not let it buy: Sign in to buy", async () => {
    await draw();
    await press("Baby Panda");
    expect(button()).toBe("Sign in to buy");
    await press("Restore purchases");
    expect(sheet().editing).toBe(true);
    expect(plugin.purchase).not.toHaveBeenCalled();
  });
});

describe("before the first Play", () => {
  it("Buy makes the account, then opens Apple's sheet with that account's token", async () => {
    await draw();
    await press("Baby Panda");
    expect(calls("POST /api/auth/device")).toEqual([]);
    await press("Buy $3.99");
    expect(calls("POST /api/auth/device")).toHaveLength(1);
    expect(plugin.purchase).toHaveBeenCalledExactlyOnceWith({ id: PANDA, appAccountToken: TOKEN });
    expect([secret, button(), keep()]).toEqual(["secret-made", "Use", KEEP]);
  });

  it("an account that came without its token is read again before Apple's sheet", async () => {
    device = async () => {
      me = account();
      const { store_token: _none, ...bare } = me;
      return Response.json({ token: "secret-made", user: bare });
    };
    await draw();
    await press("Baby Panda");
    await press("Buy $3.99");
    expect(plugin.purchase).toHaveBeenCalledExactlyOnceWith({ id: PANDA, appAccountToken: TOKEN });
  });

  it.each([
    ["the account cannot be made", async () => new Response("{}", { status: 429 })],
    ["there is no connection", () => Promise.reject(new TypeError("network"))],
  ])("%s: Apple's sheet never opens, and the line says so", async (_what, answer) => {
    device = answer;
    await draw();
    await press("Baby Panda");
    await press("Buy $3.99");
    expect(plugin.purchase).not.toHaveBeenCalled();
    expect([line(), button(), auth.state.status]).toEqual(["Couldn't complete the purchase.", "Buy $3.99", "out"]);
  });

  it.each([["Buy $3.99", "Baby Panda", line], ["Restore purchases", null, () => restoreLine()?.textContent]] as const)(
    "%s with the sign-in done but its socket not open in time: nothing is bought or restored, then or later", async (tap, tile, said) => {
      vi.useFakeTimers({ shouldAdvanceTime: true });
      socket.id = "1";
      plugin.restore.mockResolvedValue({ transactions: [sold(PANDA)] });
      await draw();
      if (tile) await press(tile);
      await press(tap);
      expect(auth.state.status).toBe("in");
      await act(async () => { await vi.advanceTimersByTimeAsync(INTENT_MS); });
      await opens();
      expect(plugin.purchase).not.toHaveBeenCalled();
      expect(calls("POST /api/store/verify")).toEqual([]);
      expect(said()).toBe(tile ? "Couldn't complete the purchase." : "Couldn't restore purchases.");
    });

  it.each([["while its socket opens", false], ["while it is read again for its token", true]])(
    "somebody who signs in %s is not charged and is told nothing", async (_when, reading) => {
      const ann = account(LINKED);
      let read: () => void = () => {};
      if (reading) {
        device = async () => {
          me = account();
          const { store_token: _none, ...bare } = me;
          const answered = globalThis.fetch;
          vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
            if (url === "/api/me") await new Promise<void>((r) => { read = r; });
            return answered(url, init);
          });
          return Response.json({ token: "secret-made", user: bare });
        };
      } else socket.id = "1";
      await draw();
      await press("Baby Panda");
      await press("Buy $3.99");
      me = ann;
      await act(async () => { auth.signedIn(ann); });
      await act(async () => { read(); });
      await opens();
      await opens();
      expect(plugin.purchase).not.toHaveBeenCalled();
      expect([auth.state.user?.name, line()]).not.toContain("Couldn't complete the purchase.");
    });

  it.each(["Buy $3.99", "Restore purchases"])("%s: somebody who signs in at any step of it is never charged for it, nor sent it as theirs", async (tap) => {
    const ann = account({ ...LINKED, store_token: "33333333-3333-4333-8333-333333333333" });
    const as: string[] = [];
    const answered = globalThis.fetch;
    vi.stubGlobal("fetch", (url: string, init?: RequestInit) => {
      if (url === "/api/store/verify") as.push(`verify ${auth.state.user?.name}`);
      return answered(url, init);
    });
    plugin.purchase.mockImplementation(async ({ id, appAccountToken }) => {
      as.push(`sheet ${appAccountToken === TOKEN ? "Quiet Spades" : "Ann"}`);
      return { status: "cancelled", id };
    });
    plugin.restore.mockResolvedValue({ transactions: [sold(PANDA)] });
    let went = 0;
    const steps = 40;
    for (let step = 0; step < steps; step += 1) {
      auth.reset();
      resetDeviceAccountForTests();
      secret = null;
      me = null;
      socket.id = "1";
      as.length = 0;
      await draw();
      await press("Baby Panda");
      await press(tap);
      await act(async () => {
        for (const f of [...socket.listeners]) f("open");
        for (let i = 0; i < step; i += 1) await Promise.resolve();
        me = ann;
        auth.signedIn(ann);
        await new Promise((r) => setTimeout(r, 1));
      });
      await opens();
      expect(as.filter((who) => who.endsWith("Ann")), `step ${step}`).toEqual([]);
      went += as.length;
      act(() => root.unmount());
      root = createRoot(host);
    }
    expect(went).toBeGreaterThan(0);                      // the sweep crossed the moment it is sent
    expect(went).toBeLessThan(steps);
    plugin.purchase.mockImplementation(async ({ id }) => ({ status: "purchased", ...sold(id) }));
  });

  it("what Apple answers is said to the account the tap made", async () => {
    plugin.purchase.mockResolvedValueOnce({ status: "pending" });
    await draw();
    await press("Baby Panda");
    await press("Buy $3.99");
    expect([auth.state.status, line()]).toEqual(["in", "Waiting for approval"]);
  });

  it("the Keychain's account that owns it already is not charged again", async () => {
    await draw();
    secret = "secret-kept";
    device = async () => { me = account({ products: [PANDA] }); return Response.json({ user: me }); };
    await press("Baby Panda");
    await press("Buy $3.99");
    expect(plugin.purchase).not.toHaveBeenCalled();
    expect([button(), keep()]).toEqual(["Use", null]);
  });

  it("Restore with nothing to restore makes no account; with something, it is made to hold it", async () => {
    await draw();
    await press("Restore purchases");
    expect(restoreLine()?.textContent).toBe("No purchases to restore.");
    expect(calls("POST /api/auth/device")).toEqual([]);
    plugin.restore.mockResolvedValueOnce({ transactions: [sold(PANDA)] });
    await press("Restore purchases");
    expect(restoreLine()?.textContent).toBe("Purchases restored.");
    expect([calls("POST /api/auth/device").length, auth.state.user?.products]).toEqual([1, [PANDA]]);
  });
});

describe("with the switch off, or on for Use alone", () => {
  beforeEach(() => { delete config.device_buy; });

  it.each([["a guest", null], ["the app's own account", { ...account(), store_token: undefined }]])("%s signs in to buy and to restore, as before", async (_who, user) => {
    me = user;
    await draw();
    await press("Baby Panda");
    expect([button(), host.querySelector(".store-price")?.textContent]).toEqual(["Sign in to buy", "$3.99"]);
    await press("Restore purchases");
    expect(sheet().editing).toBe(true);
    expect(calls("POST /api/auth/device")).toEqual([]);
    expect(plugin.restore).not.toHaveBeenCalled();
  });

  it("a signed-in account is told of another's purchase in the words it always was", async () => {
    me = account(LINKED);
    verify = () => refuse("held_by_other");
    await draw();
    await press("Baby Panda");
    await press("Buy $3.99");
    expect(line()).toBe("Your Apple ID already bought this for another account. Sign in to that account to use it.");
    expect(host.querySelector(".coll-signin-line")).toBeNull();
  });
});

it("a signed-in account buys as before: no line, and the sentence is not a button", async () => {
  me = account(LINKED);
  await draw();
  await press("Baby Panda");
  await press("Buy $3.99");
  expect([button(), keep()]).toEqual(["Use", null]);
  verify = () => refuse("held_by_other");
  await press("Lucky Cat");
  await press("Buy $3.99");
  expect([line(), host.querySelector(".coll-signin-line")]).toEqual([HELD, null]);
});

describe("which hand-over may move a purchase off another phone's own account", () => {
  const flags = () => calls("POST /api/store/verify").map((a) => a.body.restore);

  it("the player's own Buy and Restore say so; one the App Store hands over by itself does not", async () => {
    me = account();
    plugin.pending.mockResolvedValueOnce({ transactions: [sold(KOI, "8")] });
    await draw();
    expect(flags()).toEqual([undefined]);
    await press("Baby Panda");
    await press("Buy $3.99");
    plugin.restore.mockResolvedValueOnce({ transactions: [sold(PANDA)] });
    await press("Restore purchases");
    expect(flags()).toEqual([undefined, true, true]);
  });

  it("nothing says so while the switch is off", async () => {
    delete config.device_buy;
    me = account(LINKED);
    await draw();
    await press("Baby Panda");
    await press("Buy $3.99");
    plugin.restore.mockResolvedValueOnce({ transactions: [sold(PANDA)] });
    await press("Restore purchases");
    expect(calls("POST /api/store/verify").map((a) => Object.keys(a.body))).toEqual([["jws", "storefront"], ["jws", "storefront"]]);
  });

  it.each([
    ["en", "This purchase moved recently. Try again tomorrow."], ["zh-Hans", "这笔购买最近转移过，请明天再试。"], ["zh-Hant", "這筆購買最近轉移過，請明天再試。"],
  ] as const)("one that moved within a day says when to try again, by Restore and by Buy, and stays with the App Store (%s)", async (language, said) => {
    setLanguageChoice(language);
    me = account();
    verify = (body) => (String(body.jws).includes("koi") ? grant(KOI) : refuse("moved_recently"));
    plugin.restore.mockResolvedValueOnce({ transactions: [sold(KOI, "8"), sold(PANDA)] });
    await draw();
    await press(host.querySelector(".coll-restore")?.textContent ?? "");
    // the other one is restored all the same
    expect([restoreLine()?.textContent, auth.state.user?.products]).toEqual([said, [KOI]]);
    await press({ en: "Baby Panda", "zh-Hans": "熊猫宝宝", "zh-Hant": "熊貓寶寶" }[language]);
    await press(button() ?? "");
    expect(line()).toBe(said);
    expect(plugin.finish.mock.calls).toEqual([[{ transactionId: "8" }]]);
  });
});

describe("somebody else signed in while it was on its way", () => {
  const B = "33333333-3333-4333-8333-333333333333";
  const ann = () => account({ ...LINKED, store_token: B });
  const sent = () => calls("POST /api/store/verify").map((a) => ({ account: a.body.account, restore: a.body.restore }));
  /** A promise `give`n by hand. */
  const later = <T,>() => {
    let give: (v: T) => void = () => {};
    const wait = new Promise<T>((r) => { give = r; });
    return { wait, give: (v: T) => act(async () => { give(v); await new Promise((r) => setTimeout(r, 5)); }) };
  };
  const switchTo = async (user: AuthUser) => {
    me = user;
    await act(async () => { auth.signedIn(user); });
  };
  beforeEach(() => { me = account(); });

  it("a purchase they did not make is handed over for its payer, never as their Restore, and says nothing to them", async () => {
    const sheet = later<unknown>();
    plugin.purchase.mockImplementationOnce(() => sheet.wait);
    await draw();
    await press("Baby Panda");
    await press("Buy $3.99");
    await switchTo(ann());
    verify = () => refuse("held_by_other");
    await sheet.give({ status: "purchased", ...sold(PANDA) });
    expect(sent()).toEqual([{ account: B, restore: undefined }]);
    expect([line(), keep()]).not.toContain(HELD);
  });

  it.each(["Buy $3.99", "Restore purchases"])("%s, with the switch at any step after Apple answers: nothing asks to move a purchase to the second player", async (tap) => {
    let moved = 0;
    for (let step = 0; step < 30; step += 1) {
      auth.reset();
      forgetDeliveries();
      me = account();
      asked = [];
      const apple = later<unknown>();
      (tap === "Buy $3.99" ? plugin.purchase : plugin.restore).mockImplementationOnce(() => apple.wait);
      verify = () => refuse("held_by_other");
      await draw();
      await press("Baby Panda");
      await press(tap);
      const answered = apple.give(tap === "Buy $3.99" ? { status: "purchased", ...sold(PANDA) } : { transactions: [sold(PANDA)] });
      for (let i = 0; i < step; i += 1) await Promise.resolve();
      await switchTo(ann());
      await answered;
      await settle();
      expect(sent().filter((one) => one.restore && one.account !== TOKEN), `step ${step}`).toEqual([]);
      moved += sent().filter((one) => one.restore).length;
      act(() => root.unmount());
      root = createRoot(host);
    }
    expect(moved).toBeGreaterThan(0);                     // the sweep crossed the moment it is sent
    expect(moved).toBeLessThan(30);
  });

  it("a Restore stops: nothing the first player asked for is sent as the second", async () => {
    const list = later<unknown>();
    plugin.restore.mockImplementationOnce(() => list.wait);
    await draw();
    await press("Restore purchases");
    await switchTo(ann());
    await list.give({ transactions: [sold(PANDA), sold(KOI, "8")] });
    expect(sent()).toEqual([]);
    expect(restoreLine()?.textContent).toBe("");
  });

  it("a Restore part way through its list stops there, also at one waiting its turn", async () => {
    const first = later<Response>();
    plugin.restore.mockResolvedValueOnce({ transactions: [sold(PANDA), sold(KOI, "8")] });
    const answered = globalThis.fetch;
    vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
      const answer = await answered(url, init);
      return url === "/api/store/verify" && calls("POST /api/store/verify").length === 1 ? first.wait : answer;
    });
    await draw();
    await press("Restore purchases");
    expect(sent()).toEqual([{ account: TOKEN, restore: true }]);
    await switchTo(ann());
    await first.give(Response.json(account({ products: [PANDA] })));
    expect(sent()).toHaveLength(1);
    expect([auth.state.user?.name, auth.state.user?.products, restoreLine()?.textContent]).toEqual(["Ann", [], ""]);
  });

  it("a sign-in still on its way counts: its cookie may be here already", async () => {
    const signIn = later<undefined>();
    plugin.restore.mockResolvedValueOnce({ transactions: [sold(PANDA)] });
    await draw();
    void identityTurn(() => signIn.wait);
    await press("Restore purchases");
    expect(sent()).toEqual([]);
    await signIn.give(undefined);
  });

  it.each([["linked", LINKED], ["the app's own", {}]])("an account (%s) whose payer token is not here waits: its purchases are handed over once it is read, never unnamed", async (_kind, over) => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const whole = account(over);
    const { store_token: _none, ...bare } = whole;
    me = bare;
    plugin.pending.mockResolvedValue({ transactions: [sold(PANDA, "8")] });
    await draw();
    await act(async () => { await vi.advanceTimersByTimeAsync(3 * RETRY_FIRST_MS); });
    expect(sent()).toEqual([]);
    expect(plugin.finish).not.toHaveBeenCalled();
    me = whole;
    await act(async () => { await vi.advanceTimersByTimeAsync(8 * RETRY_FIRST_MS); });
    expect(sent().length).toBeGreaterThan(0);
    expect(new Set(sent().map((one) => one.account))).toEqual(new Set([TOKEN]));
    expect(plugin.finish).toHaveBeenCalledWith({ transactionId: "8" });
  });

  it("with the switch off it is handed over as it always was", async () => {
    delete config.device_buy;
    const { store_token: _none, ...bare } = account(LINKED);
    me = bare;
    plugin.pending.mockResolvedValueOnce({ transactions: [sold(PANDA, "8")] });
    await draw();
    expect(calls("POST /api/store/verify").map((a) => Object.keys(a.body))).toEqual([["jws", "storefront"]]);
  });

  it("one the server says was sent for another account is kept and handed over again", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    plugin.pending.mockResolvedValue({ transactions: [sold(PANDA, "8")] });
    verify = () => refuse("other_account");
    await draw();
    expect([sent().length, plugin.finish.mock.calls.length]).toEqual([1, 0]);
    verify = () => grant(PANDA);
    await act(async () => { await vi.advanceTimersByTimeAsync(RETRY_FIRST_MS); });
    expect(sent().length).toBeGreaterThan(1);
    expect(plugin.finish).toHaveBeenCalledWith({ transactionId: "8" });
  });
});
