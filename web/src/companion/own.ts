// The viewer's own look: the account's, or for a guest the one its device
// key draws, which is the look the server shows the table for that seat.
import type { AuthUser } from "../auth";
import { bundledPage } from "../bundledPage";
import { deviceKey } from "../deviceKey";
import { keptChoice } from "./kept";
import { guestLookFor, lookId, parseLook } from "./look";

/** The look `user` wears (null for a guest: this device's, or on the app's
 *  bundled page, which loads no account, the one kept for it). */
export function ownLook(user: AuthUser | null): string {
  if (user) return user.look ?? "";
  return bundledPage() ? deviceLook() : guestLookFor(deviceKey());
}

export const OWN_LOOK_KEY = "shengji.ownLook";
const clean = (raw: string) => lookId(parseLook(raw));
/** The signed-in account's equipped look, kept for the tables the device serves itself. */
const kept = keptChoice(OWN_LOOK_KEY, clean);

export const ownLookSaved = kept.saved;
export const loadOwnLook = kept.load;
export const ownLookRead = kept.read;

/** Keeps the look of an account the server has just confirmed (a sign-in, a
 *  launch's restore, an equip). */
export function rememberOwnLook(user: AuthUser): void {
  kept.remember(clean(ownLook(user)));
}

/** A confirmed sign-out, account deletion or a session the server says has
 *  no account: the kept look goes, on both origins. */
export const forgetOwnLook = kept.forget;

/** The look this device's player wears at a table the device serves: the
 *  kept account look, else the one a guest's device key draws, as online;
 *  the guest's while the native read is still out. */
export function deviceLook(): string {
  const look = kept.value();
  return look ? clean(look) : guestLookFor(deviceKey());
}
