// The app's own account as a buyer, where the server says it may be one
// (`device_buy`): with no Apple or Google sign-in it is sent a payer token,
// and buys and restores as any account does. Someone in the app with no
// account yet is given it by their Buy, before Apple's sheet opens, or by
// their Restore, once the App Store has found something to restore.
import type { AuthState, AuthUser } from "../auth";
import { refreshAccount } from "../companion/writes";
import { accountToMake, forOwnAccount } from "../deviceAccount";
import type { AccountHold, Moment, Sent } from "../forAccount";

/** A payer token as the server issues it (a UUID). */
export const isPayerToken = (token: unknown): token is string =>
  typeof token === "string" && /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(token);

/** Whether `user` buys here: one with an Apple or Google sign-in, or the
 *  app's own account once the server gives it a token to pay with. */
export const mayBuy = (user: AuthUser | null | undefined): boolean =>
  !!user && (user.linked !== false || isPayerToken(user.store_token));

/** Whether a Buy or a Restore makes the app's own account first. */
export const buysFirst = (state: AuthState): boolean =>
  state.device_buy === true && accountToMake(state);

/** Whether a Buy can open Apple's sheet: with the account's token, or once its tap has made one. */
export const canPay = (state: AuthState): boolean => isPayerToken(state.user?.store_token) || buysFirst(state);

/** Runs `send` for the app's own account, ready to pay: made as the first Play
 *  makes it, then read again if it came without its token. Nothing is sent
 *  with no account in time, no token, or somebody else signed in meanwhile. */
export async function forBuyer<T>(send: (as: Moment, hold: AccountHold) => T): Promise<Sent<T>> {
  const made = await forOwnAccount((as, hold) => ({ hold, ready: isPayerToken(as.user.store_token) }));
  if (!made.sent) return made;
  const { hold, ready } = made.value;
  if (!ready) await refreshAccount();
  const got = hold.now((as) => (mayBuy(as.user) ? { value: send(as, hold) } : null));
  return got.sent && got.value ? { sent: true, value: got.value.value } : { sent: false };
}
