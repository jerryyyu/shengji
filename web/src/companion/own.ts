// The viewer's own look: the account's, or for a guest the one its device
// key draws, which is the look the server shows the table for that seat.
import type { AuthState, AuthUser } from "../auth";
import { deviceKey } from "../deviceKey";
import { guestLookFor, lookId, parseLook } from "./look";

/** The look `user` wears (null for a guest: this device's). */
export function ownLook(user: AuthUser | null): string {
  return user ? user.look ?? "" : guestLookFor(deviceKey());
}

/** The signed-in account's equipped look, kept on the device so a table the
 *  device serves itself (offline, nearby) shows it with no connection. */
export const OWN_LOOK_KEY = "shengji.ownLook";

/** Keeps OWN_LOOK_KEY in step with the account: written while signed in,
 *  cleared once signed out. A load that could not reach the server keeps
 *  the last account's look, since that account is still this device's. */
export function rememberOwnLook(state: Pick<AuthState, "status" | "user">): void {
  try {
    if (state.status === "in" && state.user) localStorage.setItem(OWN_LOOK_KEY, lookId(parseLook(ownLook(state.user))));
    else if (state.status === "out" || state.status === "off") localStorage.removeItem(OWN_LOOK_KEY);
  } catch {
    /* storage refused: the guest look stands in */
  }
}

/** The look this device's player wears at a table the device serves: the
 *  kept account look, else the one a guest's device key draws, as online. */
export function deviceLook(): string {
  try {
    const kept = localStorage.getItem(OWN_LOOK_KEY);
    if (kept) return lookId(parseLook(kept));
  } catch {
    /* storage refused */
  }
  return guestLookFor(deviceKey());
}
