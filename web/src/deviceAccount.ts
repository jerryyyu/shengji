// The app's device account at the first online Play, Duo or Join: before
// that first table is asked for, sign in with the Keychain's secret, or make
// a new account and keep its secret there, so the table is asked for by the
// account, on a socket that carries it. Anywhere else the action runs at
// once, exactly as it always has.
//
// One tap is one attempt, and identity changes are serialized: one sign-in
// (with its Keychain work and the socket reopening) runs at a time, and a
// launch's restore counts as one. The tap waits at most INTENT_MS for it. Past
// that the tap is given up with nothing sent (the sign-in finishes on its own,
// and the next tap waits for it), so an action never goes out on the socket
// of an identity that is about to change. An action whose place is gone by
// the time it could go (another tab, another mode, a seat already taken)
// does not fire either.
//
// A failure never blocks play: a server with device accounts off (404), too
// many attempts (429), no connection, a refused secret (401, which also
// clears it) or a Keychain that cannot be read leave the player a guest for
// this action, and an existing secret is never replaced. A new account whose
// secret the Keychain will not keep stays signed in on the cookie, with the
// secret held in memory for this session and offered to the Keychain again
// before it is next used; no other account is made meanwhile.

import { useEffect, useState } from "react";
import {
  auth, deviceAccountsAvailable, deviceAuth, deviceSecretOutstanding, forgetDeviceSecret, identityChanging, identityTurn,
  keepDeviceSecret, settleKeychain,
} from "./auth";
import type { AuthState } from "./auth";
import { ownLook } from "./companion/own";
import { guestName } from "./guestName";
import { locale } from "./i18n/locale";
import { keychainGet } from "./keychain";
import { telemetry } from "./telemetry";
import { deviceIdiom } from "./native";
import { useT } from "./i18n";
import { holdAccount } from "./forAccount";
import type { AccountHold, Moment, Sent } from "./forAccount";
import { conn } from "./ws";

/** How long a Play, Duo or Join waits for the device's sign-in. */
export const INTENT_MS = 6000;

/** The server has device accounts off: no more asking on this page. */
let off = false;
/** The tap waiting, if any. */
let pending: { cancel: () => void } | null = null;
/** The identity change under way, if any. */
let identityOp: Promise<SetupOutcome> | null = null;
/** True while a deferred action runs, so a join it makes in turn runs at
 *  once instead of starting a second attempt. */
let inAction = false;

/** What the last attempt came to; for tests and the log. */
export type SetupOutcome = "signed_in" | "unsaved" | "restored" | "guest" | "off" | "read_failed" | "timed_out";
let lastOutcome: SetupOutcome | null = null;
export function lastSetupOutcome(): SetupOutcome | null {
  return lastOutcome;
}

/** Signs this device in, inside its identity turn. */
async function signInDevice(): Promise<SetupOutcome> {
  const outcome = await signInDeviceOnce();
  if (outcome === "read_failed" || outcome === "off" || outcome === "guest") telemetry.deviceAccount("fell_back_guest");
  return outcome;
}

async function signInDeviceOnce(): Promise<SetupOutcome> {
  // A removal or a save an earlier attempt could not finish comes first;
  // while either is refused the Keychain is not used, and no account is
  // made over a secret that may be there or is still owed to it.
  if (!(await settleKeychain())) return "read_failed";
  let token: string | null;
  try {
    token = await keychainGet();
  } catch {
    // an unreadable Keychain may hold a secret: never make a second account over it
    return "read_failed";
  }
  // a new account keeps the name and companion on the screen; with no name it
  // can keep, the server draws one in a Chinese interface's language
  const loc = locale();
  const got = await deviceAuth(token, token ? null : {
    name: guestName.name.trim() || undefined, look: ownLook(null), lang: loc === "en" ? undefined : loc,
  });
  if (got.status === 404 || got.status === 403) {
    off = true;
    auth.noDeviceAccounts?.();
    return "off";
  }
  if (got.status === 401) {
    // the account is gone: play as a guest now, a fresh one comes next time
    await forgetDeviceSecret();
    return "guest";
  }
  if (!got.user) return "guest";
  // a secret the Keychain refuses is held for this session; the cookie keeps the account
  const outcome: SetupOutcome = got.token && !(await keepDeviceSecret(got.token)) ? "unsaved" : "signed_in";
  // sent before the sign-in replaces the socket, so it goes on the guest's
  telemetry.deviceAccount(token ? "restored" : "created");
  auth.signedIn(got.user);
  return outcome;
}

/** The one identity change at a time: a tap joins the one under way. It
 *  runs in the sign-in turns every path shares, after any launch restore. */
function identity(): Promise<SetupOutcome> {
  if (!identityOp) {
    const op = auth.settled()
      .then(() => identityTurn(async (): Promise<SetupOutcome> => {
        const status = auth.state?.status;
        if (status !== "out" && status !== "off") return status === "in" ? "restored" : "guest";
        if (off) return "guest";
        return signInDevice();
      }))
      .catch((): SetupOutcome => "guest");
    identityOp = op;
    void op.then(() => { if (identityOp === op) identityOp = null; });
  }
  return identityOp;
}

/** Run `action` (an online Play, Duo or Join) as the device's account.
 *  `stillWanted` is asked before a deferred action fires; the action is
 *  also dropped when the page has moved on (its address changed).
 *  `gaveUp` runs when the wait passes INTENT_MS and the tap is dropped.
 *  The returned function cancels just this tap, leaving sign-in available
 *  to a later action. */
export function beforeOnlineSetup(action: () => void, stillWanted: () => boolean = () => true,
                                  gaveUp?: () => void, waiting?: (busy: boolean) => void): void | (() => void) {
  if (inAction || !deviceAccountsAvailable()) {
    action();
    return;
  }
  if (pending) return;
  const status = auth.state?.status;
  const settled = status === "in" || status === "error" || off;
  // a sign-in or sign-out under way (a provider switch included) goes first
  if (settled && !identityOp && !identityChanging() && !auth.isReopening?.()) {
    // a secret the Keychain refused earlier this session is offered again
    if (deviceSecretOutstanding()) void settleKeychain();
    action();
    return;
  }
  // Identity can replace the online socket, but a switch to a local table
  // retires the tap even if we come back online before sign-in finishes.
  const transport = conn.onlineTransportId;
  const where = window.location.href;
  let done = false;
  const end = () => {
    if (done) return;
    done = true;
    window.clearTimeout(timer);
    pending = null;
    waiting?.(false);
  };
  const timer = window.setTimeout(() => {
    if (done) return;
    end();
    lastOutcome = "timed_out";
    gaveUp?.();
  }, INTENT_MS);
  pending = { cancel: end };
  waiting?.(true);
  // the action goes once the identity is settled and its socket has reopened
  void identity().then(async (outcome) => { await auth.settled(); return outcome; }).then((outcome) => {
    if (done) return;
    end();
    lastOutcome = outcome;
    if (transport === null || transport !== conn.onlineTransportId) return;
    if (window.location.href !== where || !stillWanted()) return;
    inAction = true;
    try {
      action();
    } finally {
      inAction = false;
    }
  });
  return end;
}

/** Nobody has an account here yet, and a tap may make the app's own. One that
 *  could not be read may exist, so none is made over it. */
export const accountToMake = (state: AuthState): boolean => deviceAccountPending(state) && !state.accountUnread;

/** Runs `send` for the app's own account, for a tap in the Collection: signed
 *  in or made as the first Play makes it, in the same turns, and waited for as
 *  long. Nothing is sent when no account could be made, the wait ran out (also
 *  with the sign-in done and its socket still opening), or somebody else has
 *  signed in since. `hold` is for what follows later in that account's name. A
 *  Play tapped meanwhile joins the same sign-in. */
export async function forOwnAccount<T>(send: (as: Moment, hold: AccountHold) => T): Promise<Sent<T>> {
  if (!deviceAccountsAvailable()) return { sent: false };
  let timer = 0;
  const late = new Promise<null>((resolve) => { timer = window.setTimeout(resolve, INTENT_MS, null); });
  const ready = identity().then(async (outcome) => {
    // taken as the sign-in ends: whoever signs in while the socket opens is not this account
    const hold = holdAccount();
    await auth.settled();
    return { outcome, hold };
  });
  const got = await Promise.race([ready, late]);
  window.clearTimeout(timer);
  lastOutcome = got?.outcome ?? "timed_out";
  if (got?.outcome !== "signed_in" && got?.outcome !== "unsaved") return { sent: false };
  return got.hold.now((as) => send(as, got.hold));
}

/** The one line saying where the app's own account lives, by the device the
 *  shell reports: "On this iPad only" on an iPad, else "On this iPhone only". */
export function useOnThisDeviceLine(): string {
  const t = useT();
  const [pad, setPad] = useState(false);
  useEffect(() => {
    let live = true;
    void deviceIdiom().then((i) => { if (live) setPad(i === "pad"); });
    return () => { live = false; };
  }, []);
  return t(pad ? "me.onDevice.ipad" : "me.onDevice.iphone");
}

/** The app before its first online Play, with device accounts on: the
 *  player is not yet an account, but is about to be one. */
export function deviceAccountPending(state: AuthState): boolean {
  return state.deviceAccounts === true && (state.status === "out" || state.status === "off");
}

/** Whether playing Ranked is known to rate this player with no sign-in first:
 *  an account (the app's own among them), or an app whose first Play makes
 *  one. Not while who this is could not be read: they then play as a guest. */
export function playingRates(state: AuthState): boolean {
  return state.status === "in" || deviceAccountPending(state);
}

/** Test seam: forget what this page learned. */
export function resetDeviceAccountForTests(): void {
  pending?.cancel();
  off = false;
  pending = null;
  identityOp = null;
  inAction = false;
  lastOutcome = null;
}
