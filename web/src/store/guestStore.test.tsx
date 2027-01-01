// The Collection for someone signed out: in the app, what is on sale is
// offered with its price and Sign in to buy; on the website, as in the app;
// Coming soon only for what is not on sale.
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { auth } from "../auth";
import type { AuthUser } from "../auth";
import { BOARD_PRODUCTS } from "../boards/registry";
import { COMPANIONS, COMPANION_PRODUCTS } from "../companion/look";
import type { CompanionKind } from "../companion/look";
import CollectionPage from "../components/CollectionPage";
import { guestName } from "../guestName";
import { setLanguageChoice } from "../i18n";
import { forgetDeliveries, reloadShopPrices, RETRY_FIRST_MS } from "./shop";

vi.mock("../ws", async (real) => ({ ...await real<typeof import("../ws")>(),
  conn: { onlineTransportId: null, reconnect: () => {}, send: () => true } }));

const PRODUCTS = Object.values(COMPANION_PRODUCTS);
const PANDA = "com.jerryyu.shengji.companion.panda";
const COMPANIONS_SOLD = ["Spring Lamb", "Baby Panda", "Lucky Cat", "Dancing Lion", "Jade Rabbit", "Spirit Fox", "Little Dragon"];
const TABLES_SOLD = ["New Year Courtyard", "Night Market", "Koi Garden"];
const priced = (names: string[]) => names.map((n) => `${n}$3.99`);
const looks = (Object.keys(COMPANION_PRODUCTS) as CompanionKind[]).flatMap((k) => COMPANIONS[k].map((c) => (
  { id: `${k}/${c}`, unlocked: false, needs: null, product: COMPANION_PRODUCTS[k] ?? null })));
const linked: AuthUser = {
  name: "Ann", email: "ann@x", picture: null, display_name: null, name_shown: "Ann", look: "bun/plain", products: [], looks,
  linked: true, board: "classic", boards_soon: ["parlour"], store_token: "11111111-1111-4111-8111-111111111111",
  features: { collection: true, store: true, boards: true } };
const { store_token: _none, ...rest } = linked;
const device: AuthUser = { ...rest, linked: false };
/** What `/api/auth/config` says to everyone. */
let config: Record<string, unknown>;
let me: AuthUser | null;
let asked: string[];
const plugin = {
  products: vi.fn(async (_: { ids: string[] }): Promise<unknown> => ({ products: [] })),
  purchase: vi.fn(async () => ({ status: "cancelled" })),
  storefront: vi.fn(async () => ({ countryCode: "USA" })),
  pending: vi.fn(async () => ({ transactions: [{ jws: "a.b.c", productId: PANDA, transactionId: "7" }] })),
  addListener: async () => ({ remove: () => {} }), finish: vi.fn(async () => ({ finished: true })), restore: vi.fn(),
};
let host: HTMLDivElement;
let root: ReturnType<typeof createRoot>;

const settle = () => act(async () => { await new Promise((r) => setTimeout(r, 5)); });
const native = () => vi.stubGlobal("Capacitor", {
  isNativePlatform: () => true, isPluginAvailable: (n: string) => n === "ShengjiStore", registerPlugin: () => plugin });
const draw = async () => {
  await auth.init();
  await act(async () => { root.render(<CollectionPage />); });
  await settle();
};
const press = async (text: string) => {
  const found = [...host.querySelectorAll("button")].find((b) => (b.querySelector(".coll-tile-name") ?? b).textContent?.startsWith(text));
  expect(found, text).toBeDefined();
  await act(async () => { found?.click(); });
  await settle();
};
const tables = async (label = "Tables") => {
  await press(label);
  await vi.waitFor(async () => { await settle(); expect(host.querySelector(".board-stage")).not.toBeNull(); }, 20_000);
};
const headings = () => [...host.querySelectorAll(".coll-section")].map((h) => h.textContent);
const tiles = (sel: string) => [...host.querySelectorAll(`${sel} .coll-tile`)]
  .map((b) => `${b.querySelector(".coll-tile-name")?.textContent}${b.querySelector(".coll-tile-sub")?.textContent ?? ""}`);
const muted = () => host.querySelectorAll(".coll-tile.dim").length;
const button = () => host.querySelector(".coll-use")?.textContent ?? null;
const price = () => host.querySelector(".store-price")?.textContent ?? null;
const SOON = /Coming soon|即将推出/;

beforeEach(() => {
  auth.reset();
  forgetDeliveries();
  guestName.reset();
  guestName.getSnapshot();
  config = { google_client_id: "cid", collection: true, boards: true, store: true, boards_soon: ["parlour"] };
  me = null;
  asked = [];
  vi.clearAllMocks();
  plugin.products.mockImplementation(async ({ ids }) => ({ products: ids.map((id) => ({ id, displayName: id, displayPrice: "$3.99" })) }));
  plugin.storefront.mockImplementation(async () => ({ countryCode: "USA" }));
  vi.stubGlobal("fetch", async (url: string) => {
    asked.push(url);
    if (url === "/api/auth/config") return Response.json(config);
    return me ? Response.json(me) : new Response("{}", { status: 401 });
  });
  host = document.body.appendChild(document.createElement("div"));
  root = createRoot(host);
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
  vi.unstubAllGlobals();
  setLanguageChoice("system");
});

describe("in the app", () => {
  beforeEach(native);

  it.each([["a guest", null], ["the device's own account", device]])("%s sees what is on sale with its price and Sign in to buy", async (_who, user) => {
    me = user;
    await draw();
    expect(headings()).toEqual(["Yours", "More companions"]);
    expect(tiles(".coll-more")).toEqual(priced(COMPANIONS_SOLD));
    await press("Baby Panda");
    expect([price(), button()]).toEqual(["$3.99", "Sign in to buy"]);
    expect(host.querySelectorAll(".coll-swatch")).toHaveLength(COMPANIONS.panda.length);
    await tables();
    expect(tiles(".coll-more")).toEqual([...priced(TABLES_SOLD), "Winter PinesComing soon"]);
    expect(muted()).toBe(1);
    await press("Koi Garden");
    expect([price(), button()]).toEqual(["$3.99", "Sign in to buy"]);
    await press("Winter Pines");
    expect(button()).toBe("Coming soon");
  });

  it("a guest's Sign in to buy opens the sign-in sheet; nothing is bought, verified or restored", async () => {
    await draw();
    await press("Baby Panda");
    await press("Sign in to buy");
    expect(guestName.getSnapshot()).toMatchObject({ editing: true, toSignIn: true });
    expect(plugin.purchase).not.toHaveBeenCalled();
    expect(plugin.finish).not.toHaveBeenCalled();
    expect(asked).not.toContain("/api/store/verify");
  });

  it("a guest's Restore purchases opens the sign-in sheet and asks the App Store for nothing; signed in, it restores", async () => {
    await draw();
    vi.clearAllMocks();
    await press("Restore purchases");
    expect(guestName.getSnapshot()).toMatchObject({ editing: true, toSignIn: true });
    for (const [method, call] of Object.entries(plugin)) if (vi.isMockFunction(call)) expect(call, method).not.toHaveBeenCalled();
    expect(asked).not.toContain("/api/store/verify");
    expect(host.querySelector(".coll-grid-status")?.textContent).toBe("");
    me = linked;
    await act(async () => { auth.signedIn(linked); });
    await settle();
    expect(plugin.restore).not.toHaveBeenCalled();        // signing in alone restores nothing
    plugin.restore.mockResolvedValueOnce({ transactions: [] });
    await press("Restore purchases");
    expect(plugin.restore).toHaveBeenCalledOnce();
  });

  it.each([["companion", "Baby Panda"], ["table", "Koi Garden"]])("signing in keeps the same %s selected, and it can be bought", async (kind, name) => {
    await draw();
    if (kind === "table") await tables();
    await press(name);
    me = linked;
    await act(async () => { auth.signedIn(linked); });
    await settle();
    expect(host.querySelector(".coll-tile.selected .coll-tile-name")?.textContent).toBe(name);
    expect(button()).toBe("Buy $3.99");
    await press("Buy");
    expect(plugin.purchase).toHaveBeenCalledOnce();
  });

  it("reads in Chinese", async () => {
    setLanguageChoice("zh-Hans");
    await draw();
    expect(headings()).toEqual(["我的", "更多伙伴"]);
    await press("熊猫宝宝");
    expect(button()).toBe("登录后购买");
    await tables("桌布");
    await press("锦鲤池");
    expect(button()).toBe("登录后购买");
  });

  it.each([["the China mainland storefront", () => { plugin.storefront.mockResolvedValue({ countryCode: "CHN" }); }],
    ["the store off", () => { config = { ...config, store: undefined }; }]])("%s offers a guest nothing", async (_what, set) => {
    set();
    await draw();
    expect(headings()).toEqual(["Yours", "Coming soon"]);
    expect(muted()).toBe(PRODUCTS.length);
    await tables();
    expect(tiles(".coll-more").every((name) => name.endsWith("Coming soon"))).toBe(true);
    expect(host.textContent).not.toMatch(/\$|Sign in to buy|Restore/);
  });

  it("a product Apple gives no price is the one that is coming", async () => {
    plugin.products.mockImplementation(async ({ ids }) => ({
      products: ids.filter((id) => id !== PANDA).map((id) => ({ id, displayName: id, displayPrice: "$3.99" })) }));
    await draw();
    expect(tiles(".coll-soon")).toEqual(["Baby Panda"]);
    expect(tiles(".coll-more")).toEqual(priced(COMPANIONS_SOLD.filter((n) => n !== "Baby Panda")));
  });

  it("an app not shown the boards is offered the companions alone", async () => {
    config = { ...config, boards: undefined, boards_soon: undefined };
    await draw();
    expect(host.querySelector(".coll-tabs")).toBeNull();
    expect(plugin.products).toHaveBeenCalledWith({ ids: PRODUCTS });
  });

  it.each([["a guest", null], ["an account", linked]])("nothing on sale is ever called coming to %s while the store is asked, or when asking fails", async (_who, user) => {
    me = user;
    const quiet = async () => {
      expect(host.textContent).not.toMatch(SOON);
      await tables();
      expect(tiles(".coll-more")).toEqual(["Winter PinesComing soon"]);
      await press("Companions");
    };
    await act(async () => { root.render(<CollectionPage />); });
    expect(host.textContent).not.toMatch(SOON);              // the account is still loading
    let answer: (r: { countryCode: string }) => void = () => {};
    plugin.storefront.mockImplementation(() => new Promise((r) => { answer = r; }));
    plugin.products.mockRejectedValue(new Error("store_error"));
    await act(async () => { await auth.init(); });
    await quiet();
    await act(async () => { answer({ countryCode: "USA" }); });
    await settle();
    await quiet();
    plugin.products.mockImplementation(async ({ ids }) => ({ products: ids.map((id) => ({ id, displayName: id, displayPrice: "$3.99" })) }));
    await act(async () => { window.dispatchEvent(new Event("online")); });
    await settle();
    expect(tiles(".coll-more")).toEqual(priced(COMPANIONS_SOLD));
  });
});

/** The ways the App Store's region goes unread, and what asks for it again. */
const unread = [["is refused", () => Promise.reject(new Error("store_error"))], ["names no country", async () => ({ countryCode: null })]] as const;
const again = [["on its own", async () => { await vi.advanceTimersByTimeAsync(RETRY_FIRST_MS); }],
  ["when the network returns", async () => { window.dispatchEvent(new Event("online")); }], ["on a pull to refresh", async () => { reloadShopPrices(); }]] as const;

describe("a region that cannot be read", () => {
  beforeEach(() => { native(); vi.useFakeTimers({ shouldAdvanceTime: true }); });
  afterEach(() => { vi.useRealTimers(); });
  /** Nothing offered, nothing called coming, and no Restore. */
  const calm = () => {
    expect(headings()).toEqual(["Yours"]);
    expect(host.textContent).not.toMatch(SOON);
    expect(host.textContent).not.toMatch(/\$|Buy|Sign in to buy|Restore/);
    expect(plugin.products).not.toHaveBeenCalled();
  };
  const cases = unread.flatMap(([how, fail]) => again.flatMap(([when, retry]) => [["a guest", null], ["an account", linked]].map((w) => (
    [w[0], how, when, { user: w[1], fail, retry }] as [string, string, string, { user: AuthUser | null; fail: () => Promise<never>; retry: () => Promise<void> }]))));

  it.each(cases)("offers %s nothing when it %s, and is asked again %s", async (_who, _how, _when, { user, fail, retry }) => {
    me = user;
    plugin.storefront.mockImplementation(fail);
    await draw();
    calm();
    await act(retry);
    await settle();
    calm();                                               // still unread: still calm, and still asking
    plugin.storefront.mockResolvedValue({ countryCode: "USA" });
    await act(async () => { await vi.advanceTimersByTimeAsync(4 * RETRY_FIRST_MS); });
    await settle();
    expect(tiles(".coll-more")).toEqual(priced(COMPANIONS_SOLD));
    expect(host.querySelector(".coll-restore")).not.toBeNull();
  });

  it.each([["the China mainland sells nothing", "CHN", ["Yours", "Coming soon"]], ["the US sells", "USA", ["Yours", "More companions"]]])(
    "read after a guest signed in: %s", async (_what, countryCode, shown) => {
      plugin.storefront.mockRejectedValue(new Error("store_error"));
      await draw();
      me = linked;
      await act(async () => { auth.signedIn(linked); });
      await settle();
      calm();
      plugin.storefront.mockResolvedValue({ countryCode });
      await act(async () => { window.dispatchEvent(new Event("online")); });
      await settle();
      expect(headings()).toEqual(shown);
      expect(host.querySelector(".coll-restore") !== null).toBe(countryCode === "USA");
    });
});

it.each([[401, ["Yours", "More companions"]], [503, ["Yours"]]])("an account that answers %i: only a 401 makes a guest", async (status, shown) => {
  native();
  const answered = globalThis.fetch;
  let up = false;
  vi.stubGlobal("fetch", async (url: string) => (url === "/api/me" && !up ? new Response("{}", { status }) : answered(url)));
  await draw();
  expect(headings()).toEqual(shown);
  expect(host.textContent).not.toMatch(SOON);
  up = true;
  me = linked;
  await act(async () => { window.dispatchEvent(new Event("online")); });
  await settle();
  // the account that could not be read is asked for again; a guest stays one
  expect(auth.state.user?.email).toBe(status === 503 ? linked.email : undefined);
  expect(headings()).toEqual(["Yours", "More companions"]);
});

const noAnswer = () => Promise.reject(new TypeError("network"));
it.each([
  ["the account says nobody is signed in", "/api/me", async () => new Response("{}", { status: 401 })],
  ["the account cannot be read", "/api/me", async () => new Response("{}", { status: 503 })],
  ["the account cannot be reached", "/api/me", noAnswer],
  ["the config cannot be reached", "/api/auth/config", noAnswer],
  ["the config has no sign-in", "/api/auth/config", async () => Response.json({ google_client_id: null })],
])("reading the account again leaves whoever signed in meanwhile alone when %s", async (_what, held, end) => {
  const answered = globalThis.fetch;
  let answer: (r: Promise<Response>) => void = () => {};
  let again = false;
  vi.stubGlobal("fetch", (url: string) => {
    if (again && url === held) return new Promise((r) => { answer = r; });
    return url === "/api/me" ? Promise.resolve(new Response("{}", { status: 503 })) : answered(url);
  });
  await draw();
  expect(auth.state.accountUnread).toBe(true);
  again = true;
  await act(async () => { window.dispatchEvent(new Event("online")); });
  await settle();
  await act(async () => { auth.signedIn(linked); });
  const signedIn = auth.state;
  await act(async () => { answer(end()); });
  await settle();
  expect(auth.state).toEqual(signedIn);
  expect([auth.state.status, auth.state.user?.email]).toEqual(["in", linked.email]);
});

describe("on the website, which sells nothing", () => {
  it.each([["a guest", null], ["an account", linked]])("%s is sent to the app for what is on sale there, with no price", async (_who, user) => {
    me = user;
    await draw();
    expect(headings()).toEqual(["Yours", "More companions"]);
    expect(tiles(".coll-more")).toEqual(COMPANIONS_SOLD);
    expect(muted()).toBe(0);
    await press("Baby Panda");
    expect(button()).toBe("Get the app");
    expect(host.querySelector("a.coll-use")?.getAttribute("href")).toMatch(/^https:\/\/apps\.apple\.com\//);
    await tables();
    expect(tiles(".coll-more")).toEqual([...TABLES_SOLD, "Winter PinesComing soon"]);
    await press("Koi Garden");
    expect(button()).toBe("Get the app");
    expect(host.textContent).not.toMatch(/\$|Buy|Restore/);
  });

  it("with the store off everything sold is coming, as before", async () => {
    config = { ...config, store: undefined };
    await draw();
    expect(headings()).toEqual(["Yours", "Coming soon"]);
  });
});

it("every table sold is one of those above or Winter Pines", () => expect(BOARD_PRODUCTS).toHaveLength(TABLES_SOLD.length + 1));
