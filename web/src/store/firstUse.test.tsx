// Use before the first Play: in the iOS app, with the server's `device_use`,
// it makes the app's own account and puts the companion in use on it.
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { auth, identityTurn } from "../auth";
import type { AuthUser } from "../auth";
import { COMPANIONS, FREE_KINDS, guestLookFor } from "../companion/look";
import CollectionPage from "../components/CollectionPage";
import { INTENT_MS, beforeOnlineSetup, resetDeviceAccountForTests } from "../deviceAccount";
import { guestName } from "../guestName";
import { setLanguageChoice } from "../i18n";

/** The socket: none, or (`socket.id` set) one that a sign-in replaces and that opens when told. */
const socket = vi.hoisted(() => ({ id: null as string | null, listeners: new Set<(s: string) => void>() }));
vi.mock("../ws", async (real) => ({ ...await real<typeof import("../ws")>(),
  conn: { get onlineTransportId() { return socket.id; }, reconnect: () => {}, send: () => true,
          subscribeStatus: (f: (s: string) => void) => { socket.listeners.add(f); return () => { socket.listeners.delete(f); }; } } }));
const opens = () => act(async () => { for (const f of [...socket.listeners]) f("open"); await new Promise((r) => setTimeout(r, 5)); });

// one device for the file: what a guest wears is drawn from its key
vi.mock("../deviceKey", async (real) => ({ ...await real<typeof import("../deviceKey")>(), deviceKey: () => "one-device" }));

// the sweep draws the page once a step
vi.setConfig({ testTimeout: 60_000 });

type Answer = () => Promise<Response>;
const NAMES = { tractor: "Tractor", bun: "Bun", chick: "Chick", sparrow: "Sparrow" } as const;
const worn = guestLookFor("one-device").split("/")[0] as keyof typeof NAMES;
/** Two free companions the guest does not wear. */
const [ONE, TWO] = (FREE_KINDS as readonly (keyof typeof NAMES)[]).filter((k) => k !== worn && k !== "tractor");
const looks = FREE_KINDS.flatMap((k) => COMPANIONS[k].map((c, i) => (
  { id: `${k}/${c}`, unlocked: k !== "tractor" || i === 0, needs: k === "tractor" && i > 0 ? { count: "ranked_wins" as const, of: 25 } : null, product: null })));
const first = (k: keyof typeof NAMES) => `${k}/${COMPANIONS[k][0]}`;
/** The account made: the server's own first look is what the guest wore. */
const made: AuthUser = { name: "Quiet Spades", email: "", picture: null, display_name: null, name_shown: "Quiet Spades", rounds_played: 0,
  look: first(worn), looks, linked: false, features: { collection: true } };

let host: HTMLDivElement;
let root: ReturnType<typeof createRoot>;
let config: Record<string, unknown>;
let secret: string | null;
let me: () => Response;
let asked: { call: string; body: unknown; device: string | null }[];
let device: Answer;
let put: Answer;

const settle = () => act(async () => { await new Promise((r) => setTimeout(r, 5)); });
const calls = (what: string) => asked.filter((a) => a.call === what);
const shell = (platform = "ios", plugins = ["ShengjiKeychain"]) => vi.stubGlobal("Capacitor", {
  isNativePlatform: () => true, getPlatform: () => platform, isPluginAvailable: (n: string) => plugins.includes(n),
  registerPlugin: (n: string) => (n === "ShengjiKeychain" ? {
    get: async () => ({ value: secret }), set: async (o: { value: string }) => { secret = o.value; }, remove: async () => { secret = null; } } : {}) });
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
const button = () => host.querySelector<HTMLButtonElement>(".coll-use");
const line = () => host.querySelector(".coll-status")?.textContent ?? "";
const ticked = () => host.querySelector(".coll-tile:has(.coll-tick) .coll-tile-name")?.textContent;
const onStage = () => host.querySelector(".coll-tile.selected .coll-tile-name")?.textContent;
const nothingAsked = () => expect(asked.map((a) => a.call)).toEqual(["GET /api/auth/config", "GET /api/me"]);
/** An answer held until it is given. */
const held = () => {
  let give: (r: Response) => void = () => {};
  const waiting = new Promise<Response>((r) => { give = r; });
  return { answer: () => waiting, give: (r: Response) => act(async () => { give(r); await new Promise((d) => setTimeout(d, 5)); }) };
};
const created = () => Response.json({ token: "secret-made", user: made });

beforeEach(() => {
  socket.id = null;
  socket.listeners.clear();
  auth.reset();
  resetDeviceAccountForTests();
  guestName.reset();
  guestName.getSnapshot();
  config = { google_client_id: "cid", collection: true, device_accounts: true, device_use: true };
  secret = null;
  asked = [];
  me = () => new Response("{}", { status: 401 });
  device = async () => created();
  let look = made.look;
  put = async () => Response.json({ ...made, look });
  vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    const call = `${init?.method ?? "GET"} ${url}`;
    asked.push({ call, body, device: new Headers(init?.headers).get("authorization") });
    if (call === "GET /api/auth/config") return Response.json(config);
    if (call === "POST /api/auth/device") return device();
    if (call === "PUT /api/me/look") { look = body.look; return put(); }
    return me();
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

describe("in the app, before the first Play", () => {
  beforeEach(() => shell());

  it("Use makes the app's own account once, keeps its secret, and puts the companion in use", async () => {
    await draw();
    await press(NAMES[ONE]);
    expect(button()?.textContent).toBe("Use");
    nothingAsked();                                       // looking makes nothing
    await press("Use");
    expect(calls("POST /api/auth/device")).toEqual([{ call: "POST /api/auth/device", body: { look: guestLookFor("one-device") }, device: null }]);
    expect(calls("PUT /api/me/look").map((a) => a.body)).toEqual([{ look: first(ONE) }]);
    expect(secret).toBe("secret-made");
    expect(auth.state).toMatchObject({ status: "in", user: { linked: false, look: first(ONE) } });
    expect([button()?.textContent, ticked(), onStage()]).toEqual(["In use", NAMES[ONE], NAMES[ONE]]);
    expect(guestName.getSnapshot().editing).toBe(false);
    await press(NAMES[TWO]);
    await press("Use");
    expect(calls("POST /api/auth/device")).toHaveLength(1);
    expect(auth.state.user?.look).toBe(first(TWO));
  });

  it("is shown in use while the account is made, and a second tap makes no second account", async () => {
    const wait = held();
    device = wait.answer;
    await draw();
    await press(NAMES[ONE]);
    await press("Use");
    expect([button()?.textContent, button()?.disabled, ticked()]).toEqual(["In use", true, NAMES[ONE]]);
    await press(NAMES[TWO]);
    await press("Use");
    await wait.give(created());
    expect(calls("POST /api/auth/device")).toHaveLength(1);
    // the latest tap is the one put in use, and the only one sent
    expect(calls("PUT /api/me/look").map((a) => a.body)).toEqual([{ look: first(TWO) }]);
    expect([ticked(), onStage()]).toEqual([NAMES[TWO], NAMES[TWO]]);
  });

  it("a Play tapped meanwhile joins the same sign-in, and goes", async () => {
    const wait = held();
    device = wait.answer;
    await draw();
    await press(NAMES[ONE]);
    await press("Use");
    const gaveUp = vi.fn();
    const busy = vi.fn();
    beforeOnlineSetup(() => {}, () => true, gaveUp, busy);
    expect(busy).toHaveBeenLastCalledWith(true);          // held, not dropped
    await wait.give(created());
    expect(busy).toHaveBeenLastCalledWith(false);
    expect(gaveUp).not.toHaveBeenCalled();
    expect(calls("POST /api/auth/device")).toHaveLength(1);
  });

  it("signs in with the Keychain's secret instead of making a second account", async () => {
    await draw();
    secret = "secret-kept";
    device = async () => Response.json({ user: made });
    await press(NAMES[ONE]);
    await press("Use");
    expect(calls("POST /api/auth/device").map((a) => a.device)).toEqual(["Device secret-kept"]);
    expect(auth.state.user?.look).toBe(first(ONE));
  });

  it.each([
    ["too many accounts", async () => new Response("{}", { status: 429 }), "Use"],
    ["a server error", async () => new Response("{}", { status: 503 }), "Use"],
    ["no connection", () => Promise.reject(new TypeError("network")), "Use"],
    ["device accounts turned off since", async () => new Response("{}", { status: 404 }), "Sign in to use"],
  ] as [string, Answer, string][])("%s: nothing changes and the line says so, until another is looked at", async (_what, answer, then) => {
    device = answer;
    await draw();
    await press(NAMES[ONE]);
    const before = line();
    await press("Use");
    expect(line()).toBe("Couldn't save that. Try again.");
    expect([button()?.textContent, ticked(), onStage()]).toEqual([then, NAMES[worn], NAMES[ONE]]);
    expect([auth.state.status, secret, calls("PUT /api/me/look").length]).toEqual(["out", null, 0]);
    await press(NAMES[TWO]);
    await press(NAMES[ONE]);
    expect(line()).toBe(before);
    if (then !== "Use") return;
    device = async () => created();
    await press("Use");
    expect(auth.state.user?.look).toBe(first(ONE));
  });

  it("gives up as the first Play does when the server never answers, and the next tap joins the same request", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const wait = held();
    device = wait.answer;
    await draw();
    await press(NAMES[ONE]);
    await press("Use");
    await act(async () => { await vi.advanceTimersByTimeAsync(INTENT_MS); });
    expect(line()).toBe("Couldn't save that. Try again.");
    await press("Use");
    await wait.give(created());
    expect(calls("POST /api/auth/device")).toHaveLength(1);
    expect(auth.state.user?.look).toBe(first(ONE));
  });

  it("signed in but with its socket not open in time, the tap is given up: nothing is stored then or later", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    socket.id = "1";
    await draw();
    await press(NAMES[ONE]);
    await press("Use");
    expect(auth.state.status).toBe("in");
    await act(async () => { await vi.advanceTimersByTimeAsync(INTENT_MS); });
    expect([line(), button()?.textContent, ticked()]).toEqual(["Couldn't save that. Try again.", "Use", NAMES[worn]]);
    await opens();
    expect(calls("PUT /api/me/look")).toEqual([]);
    await press("Use");                                   // the account is there now: an ordinary Use
    expect([calls("PUT /api/me/look").length, calls("POST /api/auth/device").length, auth.state.user?.look]).toEqual([1, 1, first(ONE)]);
  });

  it.each([
    ["while the new account's socket opens", true],
    ["instead of the app's own account", false],
  ])("somebody who signs in %s gets nothing of the tap", async (_when, after) => {
    const ann = { ...made, email: "ann@x", name: "Ann", linked: true };
    const wait = held();
    if (!after) device = wait.answer;
    socket.id = "1";
    await draw();
    await press(NAMES[ONE]);
    // the other sign-in took its turn first, or comes as the socket opens
    let done: () => void = () => {};
    if (!after) void identityTurn(() => new Promise<void>((r) => { done = () => { auth.signedIn(ann); r(); }; }));
    await press("Use");
    if (after) await act(async () => { await identityTurn(async () => { auth.signedIn(ann); }); });
    else await act(async () => { done(); });
    await opens();
    await opens();
    expect([auth.state.user?.name, auth.state.user?.look]).toEqual(["Ann", first(worn)]);
    expect(calls("PUT /api/me/look")).toEqual([]);
    expect(line()).not.toContain("Couldn't");
  });

  it("somebody who signs in at any step after the wait gets nothing: what is sent is sent as the account that tapped", async () => {
    const ann = { ...made, email: "ann@x", name: "Ann", linked: true };
    const sentAs: (string | undefined)[] = [];
    const answered = globalThis.fetch;
    vi.stubGlobal("fetch", (url: string, init?: RequestInit) => {
      if (init?.method === "PUT") sentAs.push(auth.state.user?.name);
      return answered(url, init);
    });
    let kept = 0;
    for (let step = 0; step < 30; step += 1) {
      auth.reset();
      resetDeviceAccountForTests();
      secret = null;
      socket.id = "1";
      sentAs.length = 0;
      await draw();
      await press(NAMES[ONE]);
      await press("Use");
      await act(async () => {
        for (const f of [...socket.listeners]) f("open");
        for (let i = 0; i < step; i += 1) await Promise.resolve();
        auth.signedIn(ann);
        await new Promise((r) => setTimeout(r, 1));
      });
      await opens();
      expect(sentAs.filter((who) => who !== made.name), `step ${step}`).toEqual([]);
      kept += sentAs.length;
      act(() => root.unmount());
      root = createRoot(host);
    }
    // the sweep crossed the moment it is sent: early switches stop it, late ones do not
    expect(kept).toBeGreaterThan(0);
    expect(kept).toBeLessThan(30);
  });

  it("an account made whose choice is not stored stays, wearing what it wore", async () => {
    put = async () => new Response("{}", { status: 503 });
    await draw();
    await press(NAMES[ONE]);
    await press("Use");
    expect(auth.state).toMatchObject({ status: "in", user: { look: made.look } });
    expect([button()?.textContent, ticked()]).toEqual(["Use", NAMES[worn]]);
  });

  it("a colour still to be won says what wins it and makes nothing", async () => {
    await draw();
    await press("Tractor");
    await act(async () => { host.querySelector<HTMLElement>(".coll-swatch.locked")?.click(); });
    expect([button()?.textContent, button()?.disabled]).toEqual(["Use", true]);
    expect(line()).toContain("Win 10 ranked rounds to unlock · 0 of 10");
    nothingAsked();
  });

  it("reads in Chinese", async () => {
    setLanguageChoice("zh-Hans");
    device = async () => new Response("{}", { status: 503 });
    await draw();
    await press(ONE === "bun" ? "包子" : ONE === "chick" ? "小鸡" : "麻雀");
    expect(button()?.textContent).toBe("使用");
    await press("使用");
    expect(line()).toBe("没保存上，请再试一次。");
  });
});

describe("as before, a Sign in to use that opens the sign-in sheet", () => {
  it.each([
    ["on the website", () => {}],
    ["on another system's app", () => shell("android")],
    ["in an app from before the Keychain (1.0.1 and older)", () => shell("ios", [])],
    ["with the switch off", () => { shell(); delete config.device_use; }],
    ["with device accounts off", () => { shell(); config = { ...config, device_accounts: false }; }],
    ["when who is viewing could not be read", () => { shell(); me = () => new Response("{}", { status: 503 }); }],
  ])("%s", async (_where, set) => {
    set();
    await draw();
    await press(NAMES[ONE]);
    expect(button()?.textContent).toBe("Sign in to use");
    await press("Sign in to use");
    expect(guestName.getSnapshot().editing).toBe(true);
    expect(calls("POST /api/auth/device")).toEqual([]);
  });
});
