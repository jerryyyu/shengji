// The one "How did you hear about us?" ask (docs/design/FLOWS.md, "Where
// players heard of us"). It is asked once per device, in the device's first
// session, at its first calm moment: back on the Play tab with no table and
// no queue after a round was started (finished or left), never at a table,
// a round end or a first open. One tap answers; a dismiss is a skip. Either
// way the device is marked when the ask shows, so it never asks again, even
// when the page closes with the ask open.
//
// The answer reaches the server as one `heard` event, which the server counts
// as its enum and the page's platform alone (server/shengji/api/telemetry.py),
// never as an event of the socket. Nothing is asked offline, in a nearby
// game, on a page a script drives, or of an account that has played more
// rounds than a first session holds (a player new to this device only).
import { useSyncExternalStore } from "react";

export type HeardSource = "red" | "tiktok" | "app_store" | "web_search" | "friend" | "other" | "skip";

type Answer = Exclude<HeardSource, "skip">;

/** The answers in the order the ask lists them (skip is the dismiss). The
 *  app asks about App Store search; the website, whose visitors did not
 *  come from the App Store, asks about web search under its own key, so the
 *  two counts never mix. */
export function heardOptions(app: boolean): readonly Answer[] {
  return ["red", "tiktok", app ? "app_store" : "web_search", "friend", "other"];
}

export const HEARD_KEY = "shengji.heard";
/** A signed-in account past this many rounds played elsewhere before it came here. */
export const NEW_ACCOUNT_ROUNDS = 10;

export interface HeardFacts {
  /** The page collects telemetry now: online, no nearby game. */
  online: boolean;
  /** A script drives the page. */
  automated: boolean;
  /** The device's session bucket ("1" is its first session); null when unknown. */
  session: string | null;
  /** A round was started on this device. */
  played: boolean;
  /** On the Play tab with no table, no queue, and no other sheet open. */
  calm: boolean;
  /** The signed-in account's rounds, when there is one and the server says. */
  accountRounds: number | null;
}

function store(): Storage | null {
  try {
    return typeof localStorage === "undefined" ? null : localStorage;
  } catch {
    return null;
  }
}

/** Whether this device was already asked; a device with no storage counts as asked. */
export function heardAsked(): boolean {
  try {
    const s = store();
    return s === null || s.getItem(HEARD_KEY) !== null;
  } catch {
    return true;
  }
}

/** Whether the ask shows now. */
export function heardDue(f: HeardFacts): boolean {
  return f.online && !f.automated && f.session === "1" && f.played && f.calm
    && (f.accountRounds === null || f.accountRounds <= NEW_ACCOUNT_ROUNDS) && !heardAsked();
}

const listeners = new Set<() => void>();
let open = false;

function emit(): void {
  for (const l of listeners) l();
}

/** Shows the ask and marks the device asked, at once. */
export function openHeard(): void {
  if (open) return;
  try {
    store()?.setItem(HEARD_KEY, "1");
  } catch {
    /* storage blocked: the open ask still closes for good on this page */
  }
  open = true;
  emit();
}

export function closeHeard(): void {
  if (!open) return;
  open = false;
  emit();
}

export function useHeardOpen(): boolean {
  return useSyncExternalStore((l) => { listeners.add(l); return () => { listeners.delete(l); }; },
    () => open, () => false);
}
