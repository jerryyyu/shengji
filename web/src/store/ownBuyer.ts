// The app's own account as a buyer, where the server says it may be one
// (`device_buy`): with no Apple or Google sign-in it is sent a payer token,
// and buys and restores as any account does. Someone in the app with no
// account yet is given it by their Buy, before Apple's sheet opens, or by
// their Restore, once the App Store has found something to restore.
import { useEffect, useSyncExternalStore } from "react";
import type { AuthState } from "../auth";
import { refreshAccount } from "../companion/writes";
import { accountToMake, forOwnAccount } from "../deviceAccount";
import type { AccountHold, Moment, Sent } from "../forAccount";
import { viewerScope } from "../home/session";

/** A payer token as the server issues it (a UUID). */
export const isPayerToken = (token: unknown): token is string =>
  typeof token === "string" && /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(token);

const hasToken = (state: AuthState): boolean => isPayerToken(state.user?.store_token);

/** The first and the longest wait between reads of an account for its token. */
const READ_FIRST_MS = 2000;
const READ_MAX_MS = 30000;

// The session whose app's own account was read again and still has no token:
// the server does not let it buy (its switch was turned off since this page
// asked), so it is asked to sign in. A token that comes later says otherwise.
let without: string | null = null;
const listeners = new Set<() => void>();
const subscribe = (f: () => void) => {
  listeners.add(f);
  return () => { listeners.delete(f); };
};

/** Whether the signed-in account may buy here, ready to pay (`canPay`) or
 *  not: one with an Apple or Google sign-in, or the app's own where the server
 *  lets it. */
export function useMayBuy(state: AuthState): boolean {
  const refused = useSyncExternalStore(subscribe, () => without) === viewerScope(state);
  if (state.status !== "in" || !state.user) return false;
  return state.user.linked !== false || hasToken(state) || (state.device_buy === true && !refused);
}

/** Reads the signed-in account again until it has its payer token, on a
 *  doubling wait, while `on` and where the app's own account buys. Until then
 *  Apple's sheet stays closed. */
export function useTokenRead(state: AuthState, on: boolean): void {
  const who = viewerScope(state);
  const waiting = on && state.device_buy === true && state.status === "in" && !hasToken(state);
  useEffect(() => {
    if (!waiting) return;
    let live = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let wait = READ_FIRST_MS;
    const read = async () => {
      const user = await refreshAccount();
      if (!live || isPayerToken(user?.store_token)) return;
      if (user?.linked === false) {
        without = who;
        listeners.forEach((f) => f());
      }
      timer = setTimeout(() => { void read(); }, wait);
      wait = Math.min(wait * 2, READ_MAX_MS);
    };
    void read();
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [waiting, who]);
}

/** Whether a Buy or a Restore makes the app's own account first. */
export const buysFirst = (state: AuthState): boolean =>
  state.device_buy === true && accountToMake(state);

/** Whether a Buy can open Apple's sheet: with the account's token, or once its tap has made one. */
export const canPay = (state: AuthState): boolean => hasToken(state) || buysFirst(state);

/** Runs `send` for the app's own account, ready to pay: made as the first Play
 *  makes it, then read again if it came without its token. Nothing is sent
 *  with no account in time, no token, or somebody else signed in meanwhile. */
export async function forBuyer<T>(send: (as: Moment, hold: AccountHold) => T): Promise<Sent<T>> {
  const made = await forOwnAccount((as, hold) => ({ hold, ready: isPayerToken(as.user.store_token) }));
  if (!made.sent) return made;
  const { hold, ready } = made.value;
  if (!ready) await refreshAccount();
  const got = hold.now((as) => (isPayerToken(as.user.store_token) ? { value: send(as, hold) } : null));
  return got.sent && got.value ? { sent: true, value: got.value.value } : { sent: false };
}
