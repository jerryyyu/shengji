// The one "How did you hear about us?" ask (docs/design/FLOWS.md, "Where
// players heard of us"). It is asked once per device, after the device's
// first finished game: the first game a player sits in ends when a team
// passes A (firstGame.ts), and a first game that ends at an online table
// marks the device. The ask then waits for the next calm moment: back on the
// Play tab with no table, no queue and no other sheet open, never at a table,
// on a round end or in the page visit that asked for the App Store rating
// sheet. One tap answers; a dismiss is a skip. Either way the device is
// marked when the ask shows, so it never asks again, even when the page
// closes with the ask open; a device asked at an earlier moment stays asked.
//
// The answer reaches the server as one `heard` event, which the server counts
// as its enum and the page's platform alone (server/shengji/api/telemetry.py),
// never as an event of the socket. Nothing is asked offline, in a nearby
// game or on a page a script drives, and a first game finished offline or
// nearby marks nothing.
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
/** Set when the device's first game ends at an online table. */
export const HEARD_GAME_KEY = "shengji.heard.game";

export interface HeardFacts {
  /** The page collects telemetry now: online, no nearby game. */
  online: boolean;
  /** A script drives the page. */
  automated: boolean;
  /** The device's first game ended at an online table. */
  gameDone: boolean;
  /** On the Play tab with no table, no queue, and no other sheet open. */
  calm: boolean;
  /** This page visit asked for the App Store rating sheet. */
  ratingAsked: boolean;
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

/** The device's first game ended at an online table (firstGame.ts says when). */
export function markHeardGame(): void {
  try {
    store()?.setItem(HEARD_GAME_KEY, "1");
  } catch {
    /* storage blocked: such a device already counts as asked */
  }
}

/** Whether the device's first game ended at an online table. */
export function heardGameDone(): boolean {
  try {
    return store()?.getItem(HEARD_GAME_KEY) === "1";
  } catch {
    return false;
  }
}

/** Whether the ask shows now. */
export function heardDue(f: HeardFacts): boolean {
  return f.online && !f.automated && f.gameDone && f.calm && !f.ratingAsked && !heardAsked();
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
