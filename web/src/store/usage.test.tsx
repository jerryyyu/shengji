// What the Collection reports of its store, in its own page: the list drawn,
// the buy button drawn, tapped, and a Buy cancelled or failed, in fixed words and once each.
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { auth } from "../auth";
import type { AuthUser } from "../auth";
import { COMPANIONS, COMPANION_PRODUCTS } from "../companion/look";
import type { CompanionKind } from "../companion/look";
import CollectionPage from "../components/CollectionPage";
import { guestName } from "../guestName";
import { telemetry } from "../telemetry";
import { forgetDeliveries } from "./shop";

vi.mock("../ws", async (real) => ({ ...await real<typeof import("../ws")>(),
  conn: { onlineTransportId: null, reconnect: () => {}, send: () => false } }));

const PANDA = "com.jerryyu.shengji.companion.panda";
const KOI = "com.jerryyu.shengji.board.koi";
const looks = (Object.keys(COMPANION_PRODUCTS) as CompanionKind[]).flatMap((k) => COMPANIONS[k].map((c) => (
  { id: `${k}/${c}`, unlocked: false, needs: null, product: COMPANION_PRODUCTS[k] ?? null })));
const linked: AuthUser = {
  name: "Ann", email: "ann@x", picture: null, display_name: null, name_shown: "Ann", look: "bun/plain", products: [], looks,
  linked: true, board: "classic", store_token: "11111111-1111-4111-8111-111111111111",
  features: { collection: true, store: true, boards: true } };
const { store_token: _none, ...rest } = linked;
const device: AuthUser = { ...rest, linked: false };
let me: AuthUser | null;
let verify: () => Promise<Response>;
const plugin = {
  products: async ({ ids }: { ids: string[] }) => ({ products: ids.map((id) => ({ id, displayName: id, displayPrice: "$3.99" })) }),
  purchase: vi.fn(async (): Promise<unknown> => ({ status: "cancelled" })),
  storefront: vi.fn(async () => ({ countryCode: "USA" })), pending: async () => ({ transactions: [] }),
  addListener: async () => ({ remove: () => {} }), finish: async () => ({ finished: true }),
};
let host: HTMLDivElement;
let root: ReturnType<typeof createRoot>;

const settle = () => act(async () => { await new Promise((r) => setTimeout(r, 5)); });
const native = (withStore = true) => vi.stubGlobal("Capacitor", {
  isNativePlatform: () => true, isPluginAvailable: (n: string) => withStore && n === "ShengjiStore", registerPlugin: () => plugin });
const draw = async (user: AuthUser | null) => {
  me = user;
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
const tables = async () => {
  await press("Tables");
  await vi.waitFor(async () => { await settle(); expect(host.querySelector(".board-stage")).not.toBeNull(); }, 20_000);
};
/** Every store word said so far, in order. */
const said = () => telemetry.pending().flatMap((e) => {
  if (e.e === "offer") return [`offer:${e.what}:${e.item}`];
  return e.e === "store" ? [`${e.step}:${e.item}`] : [];
});

beforeEach(() => {
  auth.reset();
  forgetDeliveries();
  guestName.reset();
  telemetry.reset();
  verify = async () => { me = { ...linked, products: [PANDA, KOI] }; return Response.json(me); };
  plugin.purchase.mockClear().mockImplementation(async () => ({ status: "cancelled" }));
  plugin.storefront.mockImplementation(async () => ({ countryCode: "USA" }));
  vi.stubGlobal("fetch", async (url: string) => {
    if (url === "/api/auth/config") return Response.json({ google_client_id: "cid", collection: true, boards: true, store: true });
    if (url === "/api/store/verify") return verify();
    return me ? Response.json(me) : new Response("{}", { status: 401 });
  });
  host = document.body.appendChild(document.createElement("div"));
  root = createRoot(host);
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
  telemetry.reset();
  vi.unstubAllGlobals();
});

it.each([["a guest", null], ["the app's own account", device]])("in the app, %s meets the sign-in wall with a price", async (_who, user) => {
  native();
  await draw(user);
  expect(said()).toEqual(["offer:sign_in:companion"]);
  await press("Baby Panda");
  expect(said().slice(1)).toEqual(["price_shown:companion", "sign_in_shown:companion"]);
  await press("Sign in to buy");
  expect(said()).toHaveLength(3);
  await tables();
  await press("Koi Garden");
  expect(said().slice(3)).toEqual(["offer:sign_in:table", "price_shown:table", "sign_in_shown:table"]);
});

const paid = (productId: string) => async () => ({ status: "purchased", jws: "a.b.c", productId, transactionId: "1" });
const other: AuthUser = { ...linked, name: "Bo", email: "bo@x", store_token: "22222222-2222-4222-8222-222222222222" };
it.each([
  ["cancelled", async () => ({ status: "cancelled" }), null],
  [null, async () => ({ status: "pending" }), null],
  ["failed", async () => { throw new Error("store_error"); }, null],
  ["failed", paid(PANDA), async () => Response.json({ detail: { code: "held_by_other" } }, { status: 409 })],
  [null, paid(PANDA), async () => new Response("{}", { status: 503 })],
  [null, paid(PANDA), null],
] as const)("a Buy says its tap, and its end only when cancelled or failed: %s", async (end, purchase, answer) => {
  native();
  plugin.purchase.mockImplementation(purchase);
  if (answer) verify = answer;
  await draw(linked);
  await press("Baby Panda");
  await press("Buy");
  await settle();
  expect(said()).toEqual(["offer:priced:companion", "price_shown:companion", "buy_tap:companion", ...(end ? [`${end}:companion`] : [])]);
  expect(plugin.purchase).toHaveBeenCalledOnce();
  const text = JSON.stringify(telemetry.pending());
  for (const secret of ["3.99", "panda", "Ann", "a.b.c", "1111", "held", "store_error"]) expect(text).not.toContain(secret);
});

it("a Buy delivered after another account signed in says no end", async () => {
  native();
  plugin.purchase.mockImplementation(paid(PANDA));
  const delivered = vi.fn(async () => { auth.signedIn(other); return Response.json(other); });
  verify = delivered;
  await draw(linked);
  await press("Baby Panda");
  const store = vi.spyOn(telemetry, "store");       // the sign-in sends what was waiting
  await press("Buy");
  await settle();
  expect(delivered).toHaveBeenCalledOnce();
  expect(store.mock.calls).toEqual([["buy_tap", "companion"]]);
  store.mockRestore();
});

it("a Buy whose payer check keeps Apple's sheet shut says no end", async () => {
  native();
  await draw(linked);
  await press("Baby Panda");
  auth.state = { ...auth.state, user: { ...linked, store_token: "bad" } };       // gone since the button was drawn
  await press("Buy");
  expect(plugin.purchase).not.toHaveBeenCalled();
  expect(said().slice(2)).toEqual(["buy_tap:companion"]);
});

it("a table's Buy says table", async () => {
  native();
  plugin.purchase.mockImplementation(paid(KOI));
  await draw(linked);
  await tables();
  await press("Koi Garden");
  await press("Buy");
  await settle();
  expect(said()).toEqual(["offer:priced:companion", "offer:priced:table", "price_shown:table", "buy_tap:table"]);
});

it("the website sends to the app, with no price, no wall and no purchase", async () => {
  await draw(null);
  await press("Baby Panda");
  await tables();
  await press("Koi Garden");
  expect(said()).toEqual(["offer:get_app:companion", "offer:get_app:table"]);
});

it("an app with no store, and a storefront that sells nothing, say soon", async () => {
  native(false);
  await draw(linked);
  await press("Baby Panda");
  expect(said()).toEqual(["offer:soon:companion"]);
  act(() => root.unmount());
  root = createRoot(host);
  telemetry.reset();
  native();
  plugin.storefront.mockResolvedValue({ countryCode: "CHN" });
  await draw(linked);
  await tables();
  expect(said()).toEqual(["offer:soon:companion", "offer:soon:table"]);
});

it("says nothing of what is listed while the store has not answered", async () => {
  native();
  plugin.storefront.mockImplementation(() => new Promise(() => {}));
  await draw(linked);
  expect(said()).toEqual([]);
});
