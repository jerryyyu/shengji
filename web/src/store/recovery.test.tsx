// A purchase the network interrupts after the App Store has it: an approval
// the server could not be asked about, and a grant whose account cannot be
// read again. Both keep to the session they belong to.
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { auth } from "../auth";
import type { AuthUser } from "../auth";
import CollectionPage from "../components/CollectionPage";
import { viewerScope } from "../home/session";
import { forgetDeliveries, RETRY_FIRST_MS, RETRY_MAX_MS } from "./shop";
import type { SignedTransaction } from "./storeKit";

vi.mock("../ws", () => ({ conn: { onlineTransportId: null, reconnect: () => {}, send: () => true } }));

const LAMB = "com.jerryyu.shengji.companion.lamb";
const RECEIVED = "Purchase received — it'll appear in a moment.";
const lamb = (unlocked: boolean) => [{ id: "lamb/newyear", unlocked, needs: null, product: LAMB }];
const payer: AuthUser = {
  name: "Ann", email: "ann@x", picture: null, display_name: null, name_shown: "Ann", look: "bun/plain", products: [],
  looks: lamb(false), store_token: "11111111-1111-4111-8111-111111111111", features: { collection: true, store: true } };
const owner: AuthUser = { ...payer, products: [LAMB], looks: lamb(true) };
const other: AuthUser = { ...payer, email: "kim@x", store_token: "22222222-2222-4222-8222-222222222222" };

/** Lamb's transaction as Apple signs it, whose payload names who paid. */
const signed = (claims: object): SignedTransaction => ({ jws: `h.${btoa(JSON.stringify(claims))}.s`, productId: LAMB, transactionId: "7" });
const approved = signed({ appAccountToken: payer.store_token });

const reply = (body: unknown) => Response.json(body);
const offline = async (): Promise<Response> => { throw new TypeError("network"); };
/** An answer still on the wire. */
const held = () => {
  let resolve: (r: Response) => void = () => {};
  let reject: (e: Error) => void = () => {};
  const promise = new Promise<Response>((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
};
/** What the server answers, by route. */
let verify: () => Promise<Response>;
let me: () => Promise<Response>;
/** The App Store delivering a transaction outside a purchase. */
let deliver: (t: SignedTransaction) => void;
let unfinished: SignedTransaction[];
const purchase = vi.fn();
const finish = vi.fn(async () => { unfinished = []; });
const plugin = {
  purchase, finish,
  products: async ({ ids }: { ids: string[] }) => ({ products: ids.map((id) => ({ id, displayName: id, displayPrice: "$3.99" })) }),
  storefront: async () => ({ countryCode: "USA" }),
  restore: async () => ({ transactions: [approved] }),
  pending: vi.fn(async () => ({ transactions: unfinished })),
  addListener: async (_event: string, cb: typeof deliver) => { deliver = cb; return { remove: () => {} }; },
};
let host: HTMLDivElement;
let root: ReturnType<typeof createRoot>;

const settle = async () => { await act(async () => { await vi.advanceTimersByTimeAsync(10); }); };
const press = async (selector: string) => {
  await act(async () => { host.querySelector<HTMLButtonElement>(selector)?.click(); });
  await settle();
};
const status = () => host.querySelector(".coll-status")?.textContent;
const foot = () => host.querySelector(".coll-use")?.textContent;
const approve = async (t = approved) => {
  unfinished = [t];
  await act(async () => { deliver(t); });
  await settle();
};
const signIn = async (user: AuthUser) => {
  await act(async () => { auth.signedIn(user); });
  await settle();
};
const wait = async (ms: number) => { await act(async () => { await vi.advanceTimersByTimeAsync(ms); }); };
const open = async () => {
  root = createRoot(host);
  await act(async () => { root.render(<CollectionPage />); });
  await settle();
  await press(".coll-more .coll-tile");
};
/** The server back, answering `who` as the account. */
const online = (who: AuthUser) => {
  verify = async () => reply(who);
  me = async () => reply(who);
};

beforeEach(async () => {
  vi.useFakeTimers();
  forgetDeliveries();
  unfinished = [];
  finish.mockClear();
  purchase.mockReset();
  verify = async () => reply(owner);
  me = async () => reply(auth.state.user);
  vi.stubGlobal("fetch", (url: string) => (url === "/api/store/verify" ? verify() : me()));
  vi.stubGlobal("Capacitor", {
    isNativePlatform: () => true, isPluginAvailable: (n: string) => n === "ShengjiStore", registerPlugin: () => plugin });
  host = document.body.appendChild(document.createElement("div"));
  auth.signedIn(payer);
  await open();
  expect(foot()).toBe("Buy $3.99");
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

it("an approval the server could not be asked about takes Buy away and is handed over again until it lands", async () => {
  purchase.mockResolvedValue({ status: "pending" });
  await press(".coll-use");
  expect(status()).toBe("Waiting for approval");
  verify = offline;
  await approve();
  expect(status()).toBe(RECEIVED);
  expect(foot()).toBeUndefined();
  online(owner);
  await wait(RETRY_FIRST_MS);
  expect(finish).toHaveBeenCalledWith({ transactionId: "7" });
  expect(foot()).toBe("Use");
});

const refused = (detail: string) => Response.json({ detail }, { status: 409 });
const lines = () => [...host.querySelectorAll(".coll-status")].map((p) => p.textContent);
const UNTOUCHED = ["Spring Lamb · New Year", ""];

// each verification is held, the session changes, then it fails: the page says nothing of it
it.each([
  ["an approval", "another account", other, () => approve()],
  ["an approval", "the same account", payer, () => approve()],
  ["a direct purchase", "another account", other, () => press(".coll-use")],
  ["a direct purchase", "the same account", payer, () => press(".coll-use")],
  ["a restore", "another account", other, () => press(".coll-restore")],
  ["a restore", "the same account", payer, () => press(".coll-restore")],
])("%s that fails after %s signed in says nothing to that session", async (_what, _who, next, start) => {
  purchase.mockResolvedValue({ status: "purchased", ...approved });
  const asked = held();
  verify = () => asked.promise;
  await start();
  unfinished = [];
  await signIn(next);
  await act(async () => { asked.reject(new TypeError("network")); });
  await settle();
  expect(lines()).toEqual(UNTOUCHED);
  expect(foot()).toBe("Buy $3.99");
});

it("a received purchase refused after its payer signed in again says nothing to the new session", async () => {
  verify = offline;
  await approve();
  expect(status()).toBe(RECEIVED);
  const asked = held();
  verify = () => asked.promise;
  await wait(RETRY_FIRST_MS);
  unfinished = [];
  await signIn(payer);
  expect(lines()).toEqual(UNTOUCHED);
  await act(async () => { asked.resolve(refused("revoked")); });
  await settle();
  expect(lines()).toEqual(UNTOUCHED);
  expect(foot()).toBe("Buy $3.99");
});

it("Waiting for approval is not said to the next session", async () => {
  purchase.mockResolvedValue({ status: "pending" });
  await press(".coll-use");
  expect(status()).toBe("Waiting for approval");
  await signIn(other);
  expect(lines()).toEqual(UNTOUCHED);
});

it("another account's approval says nothing here, is still handed over, and its payer gets it on signing back in", async () => {
  await signIn(other);
  verify = vi.fn(offline);
  await approve();
  expect(status()).not.toBe(RECEIVED);
  expect(foot()).toBe("Buy $3.99");
  await wait(RETRY_FIRST_MS);
  expect(verify).toHaveBeenCalledTimes(2);
  await signIn(payer);
  expect(status()).toBe(RECEIVED);
  online(owner);
  await wait(RETRY_FIRST_MS);
  expect(finish).toHaveBeenCalledOnce();
  expect(foot()).toBe("Use");
});

it.each([
  ["a revoked transaction", signed({ appAccountToken: payer.store_token, revocationDate: 1 })],
  ["one that names no payer", signed({})],
  ["one that cannot be read", { ...approved, jws: "a.b.c" }],
])("%s shows no received line and is still handed over", async (_what, t) => {
  verify = vi.fn(offline);
  await approve(t);
  expect(foot()).toBe("Buy $3.99");
  expect(status()).not.toBe(RECEIVED);
  await wait(RETRY_FIRST_MS);
  expect(verify).toHaveBeenCalledTimes(2);
});

it("an approval only the App Store's list holds when the page opens is handed over until it lands, then no more", async () => {
  act(() => root.unmount());
  unfinished = [approved];
  verify = vi.fn(offline);
  await open();
  expect(status()).toBe(RECEIVED);
  await wait(RETRY_FIRST_MS);
  expect(verify).toHaveBeenCalledTimes(2);
  online(owner);
  await act(async () => { window.dispatchEvent(new Event("online")); });
  await settle();
  expect(finish).toHaveBeenCalledOnce();
  expect(foot()).toBe("Use");
  plugin.pending.mockClear();
  await wait(10 * RETRY_MAX_MS);
  expect(plugin.pending).not.toHaveBeenCalled();
});

it.each(["held_by_other", "unknown_token"])("a refusal (%s) ends the hand-over", async (detail) => {
  verify = offline;
  await approve();
  const refuse = vi.fn(async () => refused(detail));
  verify = refuse;
  await wait(10 * RETRY_MAX_MS);
  expect(refuse).toHaveBeenCalledOnce();
});

it("a grant shows Use though the account cannot be read again, and an older read does not undo it", async () => {
  purchase.mockResolvedValue({ status: "purchased", ...approved });
  const early = held();
  me = () => early.promise;
  document.dispatchEvent(new Event("visibilitychange"));
  me = offline;
  // a choice made since the page opened is not the grant's to change
  await act(async () => { auth.updated({ ...payer, look: "chick/plain" }); });
  await press(".coll-use");
  expect(finish).toHaveBeenCalledWith({ transactionId: "7" });
  expect(foot()).toBe("Use");
  await act(async () => { early.resolve(reply(payer)); });
  await settle();
  expect(foot()).toBe("Use");
  expect(auth.state.user).toMatchObject({ products: [LAMB], look: "chick/plain" });
});

it.each([
  ["signed out", () => auth.sessionExpired(viewerScope(auth.state)), null],
  ["switched account", () => auth.signedIn(other), other],
  ["signed in again", () => auth.signedIn(payer), payer],
])("a grant answered after the player %s leaves that session alone", async (_how, change, user) => {
  const asked = held();
  verify = () => asked.promise;
  me = offline;
  await approve();
  unfinished = [];
  await act(async () => { change(); });
  await act(async () => { asked.resolve(reply(owner)); });
  await settle();
  expect(auth.state.user).toEqual(user);
});
