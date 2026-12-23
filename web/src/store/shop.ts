// The store's state and its purchases. The store (the Collection's More
// companions, its boards and Restore purchases) is shown only where it can sell: in an
// app build with the StoreKit plugin, to an account the server turned the
// store on for (`features.store`), and never on the China mainland
// storefront. Every purchase is Apple's signed transaction handed to
// the server (`verifyPurchase`); the account the server then reports is what
// the page shows as owned.
import { useEffect, useState, useSyncExternalStore } from "react";
import { auth, useAuth, verifyPurchase } from "../auth";
import type { AuthState, AuthUser } from "../auth";
import { boardsShown } from "../boards/own";
import { BOARD_PRODUCTS } from "../boards/registry";
import { COMPANION_PRODUCTS } from "../companion/look";
import { refreshAccount, takeGrant } from "../companion/writes";
import { viewerScope } from "../home/session";
import type { MessageKey } from "../i18n";
import { haptic, isNative } from "../native";
import {
  onStoreTransaction, storeFinish, storeKitAvailable, storePending, storeProducts, storePurchase, storeRestore,
  storeStorefront,
} from "./storeKit";
import type { SignedTransaction } from "./storeKit";
import { holdAccount } from "../forAccount";
import type { AccountHold, Moment, Sent } from "../forAccount";
import { forgetBought, noteBought } from "./keep";
import { buysFirst, forBuyer, isPayerToken, useMayBuy, useTokenRead } from "./ownBuyer";

/** The storefront that sells nothing. */
export const NO_SALES_STOREFRONT = "CHN";

/** The App Store products the store sells to everyone it is shown to. */
export const SOLD_PRODUCTS: readonly string[] = Object.values(COMPANION_PRODUCTS).filter((p): p is string => !!p);
/** Those and the boards', for an account shown the boards. */
const WITH_BOARDS: readonly string[] = [...SOLD_PRODUCTS, ...BOARD_PRODUCTS];

let storefront: string | null = null;

const signedIn = (): AuthUser | null => (auth.state.status === "in" ? auth.state.user : null);

/** Whether who is viewing could not be read: no answer, which makes nobody a guest. */
const viewerUnread = (state: AuthState): boolean => state.status === "error" || state.accountUnread === true;

/** Whether the server's store is on for this viewer: by the account's own
 *  word, or, for someone signed out who can sign in, by everyone's. */
const storeOn = (state: AuthState): boolean =>
  (state.status === "out" ? state.store === true && !!state.clientId && !viewerUnread(state) : state.user?.features?.store === true);

/** The refusals no later presentation can turn into a grant (the server's
 *  `purchases.PERMANENT_REFUSALS`): another account holds it (the payer, once
 *  the server gave it to them), it was refunded, or it is another app's.
 *  Only after one of these, or a grant, is a transaction acknowledged. Every
 *  other refusal (`unknown_token`, a check that depends on the storefront or
 *  the environment, a product not sold yet, no session, the store off, no
 *  network, a 5xx) leaves it with the App Store, which hands it over again. */
export const PERMANENT_REFUSALS = new Set(["held_by_other", "revoked", "wrong_app"]);

/** What the store's one status line says for a refusal, in place of its
 *  code: Apple charged and the server has not answered yet (`received`),
 *  another account holds it (where to use it), it was refunded, else
 *  the purchase or the restore did not complete. Null when the account has
 *  no session to buy with (`sign_in_required`, 401): the answer is the
 *  sign-in flow, not a line. */
export function refusalMessage(err: unknown, during: "buy" | "restore"): MessageKey | null {
  const e = err as { reason?: unknown; status?: unknown };
  if (e?.reason === "sign_in_required" || e?.status === 401) return null;
  if ((err as { received?: unknown })?.received === true) return "home.shopReceived";
  if (e?.reason === "held_by_other") return auth.state.device_buy ? "home.shopHeld" : "home.shopHeldByOther";
  if (e?.reason === "revoked") return "home.shopRefunded";
  if (e?.reason === "moved_recently") return "home.shopMoved";
  return during === "buy" ? "home.shopFailed" : "home.restoreFailed";
}

const isPermanent = (err: unknown) => PERMANENT_REFUSALS.has((err as { reason?: string })?.reason ?? "");

// One delivery at a time: each is verified and acknowledged in turn, and the
// account is then read again (`refreshAccount`, whose latest read wins), so
// an older answer never replaces a newer one.
let chain: Promise<unknown> = Promise.resolve();
function serial<T>(task: () => Promise<T>): Promise<T> {
  const next = chain.then(task, task);
  chain = next.catch(() => {});
  return next;
}

type Asked = { by: "buy" | "restore"; hold: AccountHold };

/** Hands `t` to the server for the account of `as`. Where the server takes
 *  purchases off a device account (`device_buy`) it is told which account this
 *  is, by its payer token, and settles nothing under another session, whose
 *  cookie can be here before this page knows of it. Null, and nothing sent,
 *  while that token is not here yet: it is never handed over unnamed. */
function present(as: Moment, t: SignedTransaction, restore: boolean): Promise<AuthUser> | null {
  if (!auth.state.device_buy) return verifyPurchase(as, t.jws, storefront);
  const account = payerOf(as.user);
  return account ? verifyPurchase(as, t.jws, storefront, { account, ...(restore ? { restore } : {}) }) : null;
}

/** Sends `t` for the account that `asked`, else for the one signed in now.
 *  Null when nothing is to be sent, for the rest of a Restore whose player has
 *  gone; throws when it is not known yet whose it would be. */
function send(t: SignedTransaction, asked: Asked | undefined): Promise<AuthUser> | null {
  const mine = asked?.hold.now((as) => present(as, t, true));
  if (asked?.by === "restore" && !mine?.sent) return null;
  const sent = mine?.sent ? mine : holdAccount().now((as) => present(as, t, false));
  if (!sent.sent || !sent.value) throw new Error("not known yet whose it would be");
  return sent.value;
}

/** Deliver a transaction to the server and acknowledge it to the App Store
 *  once the server has settled it (a grant, or a permanent refusal).
 *  Resolves with the products the server confirmed for the presenting
 *  session, or null when there is no session to present it; rejects with
 *  the refusal (`reason`, `status`). The granted account is shown at once,
 *  and read again afterwards. `asked`: the player's own Buy or Restore, which
 *  alone may take it off another phone's own account. Once
 *  somebody else is signed in the rest of a Restore is not sent (null), and a
 *  purchase just paid for is handed over as any other, for the server to give
 *  to its payer. While somebody is signing in, or the account's payer token is
 *  not here, nothing is: it is tried again. */
function deliver(t: SignedTransaction, asked?: Asked): Promise<string[] | null> {
  return serial(async () => {
    if (!signedIn()) return null;
    const scope = viewerScope(auth.state);
    try {
      const answer = send(t, asked);
      if (!answer) return null;
      const user = await answer;
      takeGrant(user, scope);
      if (t.transactionId) await storeFinish(t.transactionId).catch(() => {});
      // the received purchase this transaction is has its outcome: granted, so the owned state says it
      settleDelivery(t, null);
      return user.products ?? [];
    } catch (err) {
      // an unverified one is finished only on a grant: a refusal of it may be the device's fault
      if (t.transactionId && isPermanent(err) && !t.unverified) await storeFinish(t.transactionId).catch(() => {});
      // refused for any reason but a passing one: the received purchase it is has its outcome
      if (!isTransient(err)) settleDelivery(t, err);
      else unsettled.forEach((f) => f());
      throw err;
    } finally {
      await refreshAccount().catch(() => null);
    }
  });
}

/** A refusal the same hand-over may pass in a moment: no answer (no
 *  network), too many requests, a 5xx, or one that reached the server as
 *  somebody else was signing in. */
function isTransient(err: unknown): boolean {
  const s = (err as { status?: unknown })?.status;
  return typeof s !== "number" || s === 0 || s === 429 || s >= 500 || (err as { reason?: unknown }).reason === "other_account";
}

/** What became of a purchase Apple charged for while the server could not
 *  be reached: still being handed over (`received`), or refused for good or
 *  for a reason a retry cannot pass (`refused`). Each belongs to the paying
 *  account and the product (`deliveryKey`) and to its one transaction
 *  (`transaction`: the App Store's id, else the signed transaction), so
 *  another transaction's answer, an older one of the same product among
 *  them, never settles it. A grant removes it: the account then owns the
 *  product. It lasts the session, so a tile change does not drop it; a new
 *  Buy of the product, or another account, starts over. */
export type Delivery = { state: "received" } | { state: "refused"; err: unknown };
type Entry = { transaction: string; delivery: Delivery };
const deliveries = new Map<string, Entry>();
// the account (`useShop`'s) the received purchases were last kept for
let deliveriesFor: string | null | undefined;
const deliveryListeners = new Set<() => void>();
const deliveryKey = (payer: string, product: string) => `${payer}|${product}`;
const transactionOf = (t: SignedTransaction) => t.transactionId || t.jws;
const notifyDeliveries = () => deliveryListeners.forEach((f) => f());
const subscribeDeliveries = (f: () => void) => {
  deliveryListeners.add(f);
  return () => { deliveryListeners.delete(f); };
};
const payerOf = (u: AuthUser | null | undefined) => (u && isPayerToken(u.store_token) ? u.store_token : null);

/** The answer to `t` settles the received purchase it is, if any: removed
 *  on a grant (`err` null), else refused with `err`. */
function settleDelivery(t: SignedTransaction, err: unknown) {
  const id = transactionOf(t);
  for (const [key, e] of deliveries) {
    if (e.transaction !== id || e.delivery.state !== "received") continue;
    if (err === null) deliveries.delete(key);
    else deliveries.set(key, { transaction: id, delivery: { state: "refused", err } });
    notifyDeliveries();
  }
}

/** The outcome of the signed-in account's received purchase of `product`, if any. */
export function useDelivery(product: string | null | undefined): Delivery | undefined {
  const account = useAuth();
  const payer = payerOf(account.status === "in" ? account.user : null);
  return useSyncExternalStore(subscribeDeliveries,
    () => (product && payer ? deliveries.get(deliveryKey(payer, product))?.delivery : undefined));
}

/** Forget the signed-in account's outcome for `product` (shown, or a new Buy of it). */
export function clearDelivery(product: string): void {
  const payer = payerOf(signedIn());
  if (payer && deliveries.delete(deliveryKey(payer, product))) notifyDeliveries();
}

/** Forget every received purchase's outcome: another account signed in (or
 *  a test's new session). */
export function forgetDeliveries(): void {
  forgetBought();
  if (deliveries.size === 0) return;
  deliveries.clear();
  notifyDeliveries();
}

/** Hand the server every transaction the App Store still holds unfinished.
 *  False when the App Store's list could not be read. */
async function recoverPending(): Promise<boolean> {
  let list: SignedTransaction[];
  try {
    list = await storePending();
  } catch {
    return false;
  }
  for (const t of list) await handOver(t);
  return true;
}

/** The first and the longest wait between hand-overs of a purchase Apple
 *  charged for while the server could not be reached. */
export const RETRY_FIRST_MS = 2000;
export const RETRY_MAX_MS = 30000;

// Called when the server could not be reached with a transaction: the shown
// store reads the App Store's unfinished ones again, whoever they belong to.
const unsettled = new Set<() => void>();
function awaitDelivery(payer: string, product: string, t: SignedTransaction) {
  deliveries.set(deliveryKey(payer, product), { transaction: transactionOf(t), delivery: { state: "received" } });
  notifyDeliveries();
}

/** What Apple signed in `jws`, read only to choose what is shown: the server
 *  verifies it. Empty when it cannot be read. */
function claimsOf(jws: string): { appAccountToken?: unknown; revocationDate?: unknown } {
  try {
    return JSON.parse(atob((jws.split(".")[1] ?? "").replace(/-/g, "+").replace(/_/g, "/"))) ?? {};
  } catch {
    return {};
  }
}

/** Whether `t` is a purchase, not a refund, that Apple signed as paid by `payer`. */
function paidBy(t: SignedTransaction, payer: string): boolean {
  const { appAccountToken: token, revocationDate } = claimsOf(t.jws);
  return !t.unverified && revocationDate == null && typeof token === "string" && token.toLowerCase() === payer.toLowerCase();
}

/** Deliver a transaction that arrived outside a purchase. One an outage kept
 *  from the server is said to be received only to the account that paid, in
 *  the session it was handed over in. */
async function handOver(t: SignedTransaction): Promise<void> {
  const scope = viewerScope(auth.state);
  await deliver(t).then((granted) => { if (granted?.includes(t.productId) && viewerScope(auth.state) === scope) noteBought(t.productId); }, (err: unknown) => {
    const user = signedIn();
    const payer = payerOf(user);
    if (viewerScope(auth.state) !== scope || !isTransient(err) || !payer || !paidBy(t, payer) || user?.products?.includes(t.productId)) return;
    if (deliveries.get(deliveryKey(payer, t.productId))?.delivery.state !== "received") awaitDelivery(payer, t.productId, t);
  });
}

export type BuyOutcome = "owned" | "cancelled" | "pending" | "none";

/** `buy` for someone with no account yet: the app's own is made first, before
 *  Apple's sheet opens, and `made` told, also when it came too late to buy
 *  with. The Keychain's account may own `product` already: then nothing is
 *  bought. */
export async function buyFirst(product: string, made: () => void): Promise<BuyOutcome> {
  const bought = await forBuyer((as, hold) => (as.user.products?.includes(product) ? "none" : buy(product, hold)));
  if (signedIn()?.linked !== true) made();
  if (!bought.sent) throw new Error("no account to buy with");
  return bought.value;
}

/** Buy `product` for the account of `hold`, the one signed in. The account's `store_token` is
 *  bound to the purchase before Apple's sheet opens, so Apple signs which
 *  account paid and the server grants it to that account whoever presents
 *  it; without a valid token the sheet is never opened ("none"). Resolves
 *  "owned" only when the server confirmed the grant to the same session that
 *  opened the sheet; "none" when the session changed meanwhile (the payer
 *  still gets it); rejects with the refusal. */
export async function buy(product: string, hold: AccountHold = holdAccount()): Promise<BuyOutcome> {
  const scope = viewerScope(auth.state);
  const sheet = hold.now((as) => {
    const payer = payerOf(as.user);
    if (!payer) return null;
    clearDelivery(product);
    return { payer, opened: storePurchase(as, product) };
  });
  if (!sheet.sent) throw new Error("somebody is signing in");
  if (!sheet.value) return "none";
  const { payer } = sheet.value;
  const result = await sheet.value.opened;
  if (result.status === "cancelled" || result.status === "pending") return result.status;
  // an unverified purchase with its JWS goes to the server like any other, which
  // decides; an older shell's bare "unverified" has nothing to send
  if (!("jws" in result)) throw Object.assign(new Error("unverified"), { status: 0, reason: "unverified" });
  const { jws, productId, transactionId, unverified } = result;
  const same = () => viewerScope(auth.state) === scope && !!signedIn();
  let granted: string[] | null;
  try {
    granted = await deliver({ jws, productId, ...(transactionId ? { transactionId } : {}), ...(unverified ? { unverified } : {}) }, { by: "buy", hold });
  } catch (err) {
    if (!same()) return "none";
    if (isTransient(err) && !unverified) {
      // Apple charged; the transaction stays unfinished and is handed over again
      awaitDelivery(payer, product, { jws, productId, ...(transactionId ? { transactionId } : {}) });
      throw Object.assign(err instanceof Error ? err : new Error("verify"), { received: true });
    }
    throw err;
  }
  if (!same() || !granted?.includes(product)) return "none";
  noteBought(product);
  haptic("won");
  return "owned";
}

/** What the App Store has to restore, and the account to hold it: the one that
 *  asked, or the one `ready` makes. */
async function restorable(ready?: () => Promise<Sent<AccountHold>>): Promise<{ list: SignedTransaction[]; whole: boolean; hold: AccountHold }> {
  const asker = holdAccount();
  const found = await storeRestore();
  if (found.list.length === 0 || !ready) return { ...found, hold: asker };
  const made = await ready();
  if (!made.sent) throw new Error("no account to restore to");
  return { ...found, hold: made.value };
}

/** Restore purchases: everything the Apple account owns, verified again.
 *  A permanent refusal is settled (acknowledged) and a refusal that may pass
 *  later keeps its transaction. Once every transaction has been tried, it
 *  rejects with the first refusal that may pass later; else when the App
 *  Store's list could not all be read; else with another
 *  account's hold of any of them, though others were restored; else resolves
 *  with what to say: restored when any was, or that nothing was found; else
 *  rejects with the refusal, a refund before any other. `ready` makes the
 *  account that is to hold what was found, for someone who has none. */
export async function restorePurchases(ready?: () => Promise<Sent<AccountHold>>): Promise<MessageKey> {
  const { list, whole, hold } = await restorable(ready);
  let retry: unknown = null;
  let restored = false;
  const refused: unknown[] = [];
  for (const t of list) {
    await deliver(t, { by: "restore", hold }).then(
      (granted) => {
        if (granted) restored = true;
        else retry ??= new Error("somebody else signed in");
      },
      (err: unknown) => {
        if (!isPermanent(err)) retry ??= err;
        else refused.push(err);
      });
  }
  if (retry !== null) throw retry;
  if (!whole) throw new Error("restore list unread");
  const kind = (reason: string) => refused.find((e) => (e as { reason?: string }).reason === reason);
  const held = kind("held_by_other");
  if (held) throw held;
  if (restored) return "home.restored";
  if (refused.length === 0) return "home.restoreNone";
  throw kind("revoked") ?? refused[0];
}

/** Whether the viewer must sign in with Apple or Google before buying or
 *  restoring: nobody signed in, or the app's own device account, unless the
 *  server lets that one buy (`ownBuyer.ts`). */
export function useSignInFirst(): boolean {
  const account = useAuth();
  const mayBuy = useMayBuy(account);
  if (account.status === "in") return !mayBuy;
  return account.status === "out" && !buysFirst(account);
}

const priceListeners = new Set<() => void>();

/** Ask StoreKit again for every sold product's price while any of them
 *  has none (a pull to refresh on the Collection). */
export function reloadShopPrices(): void {
  priceListeners.forEach((f) => f());
}

export interface ShopState {
  /** The store may be shown. */
  shown: boolean;
  /** StoreKit's localized price per product, once it answers. */
  prices: Record<string, string>;
  /** Whether `shown` is final: false while the account loads or cannot be
   *  read, and while the App Store's storefront or prices are out or failed. */
  settled: boolean;
  /** On the website, which sells nothing: the app sells to this viewer. */
  inApp: boolean;
  /** Restore purchases may be offered: the storefront sells to this
   *  viewer, whether or not StoreKit has priced any product. */
  restore: boolean;
}

/** The store's visibility and prices for this viewer; while it is
 *  shown, transactions the App Store delivers outside a purchase (Ask to
 *  Buy approved, a purchase on another device) are verified as they come,
 *  and any the App Store still holds unfinished are handed over again. */
export function useShop(): ShopState {
  const account = useAuth();
  const user = account.status === "in" ? account.user : null;
  const allowed = storeOn(account) && storeKitAvailable();
  const unread = viewerUnread(account);
  // an account that could not be read is asked for again while the page is open
  useEffect(() => {
    if (!unread) return;
    const init = () => { void auth.init(); };
    const timer = setInterval(init, RETRY_MAX_MS);
    priceListeners.add(init);
    window.addEventListener("online", init);
    return () => { clearInterval(timer); priceListeners.delete(init); window.removeEventListener("online", init); };
  }, [unread]);
  const products = boardsShown(account) ? WITH_BOARDS : SOLD_PRODUCTS;
  const [state, setState] = useState<Pick<ShopState, "shown" | "prices" | "settled">>({ shown: false, prices: {}, settled: false });
  // the storefront sells: purchases the App Store holds are handed over
  // whether or not StoreKit has priced anything yet
  const [selling, setSelling] = useState(false);
  useEffect(() => {
    setSelling(false);
    if (!allowed) {
      setState({ shown: false, prices: {}, settled: false });
      return;
    }
    setState({ shown: false, prices: {}, settled: false });
    let live = true;
    // The store is shown once StoreKit has priced at least one product; a
    // product it did not price is not sold here (Coming soon), never a Buy
    // with no price. While any product is unpriced, a pull to refresh or the
    // network coming back asks StoreKit again for all of them. A region or
    // prices that could not be read say nothing of what is sold: the store
    // stays unsettled, and is asked again on a doubling wait.
    let region: string | null = null;
    let asking = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let wait = RETRY_FIRST_MS;
    let prices: Record<string, string> = {};
    /** False when the region or the prices could not be read. */
    const read = async (): Promise<boolean> => {
      region ??= await storeStorefront();
      if (!live || region === null) return !live;
      storefront = region;
      if (region === NO_SALES_STOREFRONT) {
        setState({ shown: false, prices: {}, settled: true });
        return true;
      }
      setSelling(true);
      const found = await storeProducts(products).catch(() => null);
      if (!live || !found) return !live;
      prices = { ...prices, ...Object.fromEntries(found.filter((p) => p.displayPrice).map((p) => [p.id, p.displayPrice])) };
      setState({ shown: Object.keys(prices).length > 0, prices, settled: true });
      return true;
    };
    const ask = async () => {
      if (asking) return;
      asking = true;
      clearTimeout(timer);
      const answered = await read().finally(() => { asking = false; });
      if (answered || !live) return;
      timer = setTimeout(() => { void ask(); }, wait);
      wait = Math.min(wait * 2, RETRY_MAX_MS);
    };
    const retry = () => {
      if (region === NO_SALES_STOREFRONT || products.every((id) => prices[id])) return;
      wait = RETRY_FIRST_MS;
      void ask();
    };
    priceListeners.add(retry);
    window.addEventListener("online", retry);
    void ask();
    const off = onStoreTransaction((t) => { void handOver(t); });
    return () => {
      live = false;
      clearTimeout(timer);
      off();
      priceListeners.delete(retry);
      window.removeEventListener("online", retry);
    };
  }, [allowed, products]);
  // The App Store's unfinished transactions go to the server whenever the
  // account that would receive them changes while the store is shown: on
  // opening, and in place when a device account signs in (same store access,
  // new identity and token), so an approved purchase lands without leaving
  // the page.
  // received purchases belong to the session they were made in: a sign-in,
  // the same account's too, starts over
  const who = user ? `${viewerScope(account)}|${user.store_token ?? ""}` : null;
  useEffect(() => {
    if (deliveriesFor !== undefined && deliveriesFor !== who) forgetDeliveries();
    deliveriesFor = who;
  }, [who]);
  const eligible = useMayBuy(account) && selling;
  useTokenRead(account, selling);
  const payer = eligible ? who : null;
  // One the server could not be asked about is handed over again on a doubling
  // wait while the store is shown, and at once when the network comes back.
  useEffect(() => {
    if (!selling) return;
    let live = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let wait = RETRY_FIRST_MS;
    let running = false;
    const again = () => {
      if (!live || timer !== undefined) return;
      timer = setTimeout(() => { void attempt(); }, wait);
      wait = Math.min(wait * 2, RETRY_MAX_MS);
    };
    const attempt = async () => {
      timer = undefined;
      if (running) return again();
      running = true;
      const read = await recoverPending().finally(() => { running = false; });
      if (!read) again();
      else if (timer === undefined) wait = RETRY_FIRST_MS;
    };
    const now = () => {
      clearTimeout(timer);
      wait = RETRY_FIRST_MS;
      void attempt();
    };
    unsettled.add(again);
    window.addEventListener("online", now);
    now();
    return () => {
      live = false;
      clearTimeout(timer);
      unsettled.delete(again);
      window.removeEventListener("online", now);
    };
  }, [selling, payer]);
  // a viewer the store is never shown to is settled as soon as they are known
  const known = account.status !== "loading" && !unread;
  return allowed ? { ...state, restore: selling, inApp: false }
    : { shown: false, prices: {}, settled: known, restore: false, inApp: !isNative() && storeOn(account) };
}
