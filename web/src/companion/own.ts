// The viewer's own look: the account's, or for a guest the one its device
// key draws, which is the look the server shows the table for that seat.
import type { AuthUser } from "../auth";
import { deviceKey } from "../deviceKey";
import { nativeStore } from "../i18n/locale";
import { guestLookFor, lookId, parseLook } from "./look";

/** The look `user` wears (null for a guest: this device's). */
export function ownLook(user: AuthUser | null): string {
  return user ? user.look ?? "" : guestLookFor(deviceKey());
}

/** The signed-in account's equipped look, kept on the device so a table the
 *  device serves itself (offline, nearby) shows it with no connection. In
 *  the app it lives in the native store as well: the hosted page and the
 *  bundled offline page are two origins with two localStorages, and the
 *  bundled page never loads the account. There an empty value is a
 *  confirmed sign-out, and no value at all is an install that has not
 *  stored one yet. */
export const OWN_LOOK_KEY = "shengji.ownLook";

function keepLocal(look: string | null): void {
  try {
    if (look) localStorage.setItem(OWN_LOOK_KEY, look);
    else localStorage.removeItem(OWN_LOOK_KEY);
  } catch {
    /* storage refused: the guest look stands in */
  }
}

function keptLocal(): string | null {
  try {
    return localStorage.getItem(OWN_LOOK_KEY) || null;
  } catch {
    return null;
  }
}

let saving: Promise<void> = Promise.resolve();

function writeNative(value: string): void {
  const write = nativeStore("set");
  if (!write) return;
  saving = write({ key: OWN_LOOK_KEY, value }).then(() => undefined, () => undefined);
}

/** Settles once the last kept look has reached the native store. */
export function ownLookSaved(): Promise<void> {
  return saving;
}

/** Keeps the look of an account the server has just confirmed (a sign-in, a
 *  launch's restore, an equip), on this origin and in the native store. */
export function rememberOwnLook(user: AuthUser): void {
  const look = lookId(parseLook(ownLook(user)));
  keepLocal(look);
  writeNative(look);
}

/** A confirmed sign-out or account deletion: the kept look goes, on both
 *  origins (the native value is left empty, which reads as signed out). */
export function forgetOwnLook(): void {
  keepLocal(null);
  writeNative("");
}

/** How long the first render waits for the native store. */
export const OWN_LOOK_READ_MS = 400;

/** In the app, reads the kept look from the native store into this origin
 *  before the first render (main.tsx waits on it), so the bundled page
 *  shows the account's look the hosted page last confirmed. Null outside
 *  the app. */
export function loadOwnLook(waitMs = OWN_LOOK_READ_MS): Promise<void> | null {
  const read = nativeStore("get");
  if (!read) return null;
  let timer: ReturnType<typeof setTimeout> | undefined;
  const late = new Promise<"late">((resolve) => { timer = setTimeout(() => resolve("late"), waitMs); });
  return Promise.race([read({ key: OWN_LOOK_KEY }), late])
    .then((r) => {
      if (r === "late") return;
      const stored = (r as { value?: unknown } | undefined)?.value;
      if (typeof stored === "string") {
        keepLocal(stored ? lookId(parseLook(stored)) : null);
        return;
      }
      // nothing stored natively yet: this origin's own kept look becomes the app's
      const local = keptLocal();
      if (local) writeNative(local);
    }, () => undefined)
    .finally(() => clearTimeout(timer));
}

/** The look this device's player wears at a table the device serves: the
 *  kept account look, else the one a guest's device key draws, as online. */
export function deviceLook(): string {
  const kept = keptLocal();
  return kept ? lookId(parseLook(kept)) : guestLookFor(deviceKey());
}
