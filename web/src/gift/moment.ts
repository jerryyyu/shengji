// When the gift is shown (docs/design/FLOWS.md, "Winter Pines' gift"): once
// per account, to a player the server says one waits for (`gift_waiting`),
// on a calm Play tab after a round they played to its end at an online table
// in this visit. Showing it tells the server, so no other device shows it
// again; this device keeps that it was shown until the server has heard.
import { useSyncExternalStore } from "react";
import type { AuthUser } from "../auth";
import { lookAccount } from "../companion/seen";
import { refreshAccount } from "../companion/writes";

export type Showing = "gift" | "preview";
const KEY = "shengji.giftShown";

let showing: Showing | null = null;
let finished = false;
/** The accounts shown it since this page loaded, for a device that keeps nothing. */
const here = new Set<string>();
const listeners = new Set<() => void>();
function show(next: Showing | null): void {
  showing = next;
  for (const l of listeners) l();
}

/** A round this player played ended at an online table. */
export function noteFinished(): void { finished = true; }
/** Another ask took this moment: the gift waits for the next round played. */
export function passMoment(): void { finished = false; }
export const momentCome = (): boolean => finished;

export const useGiftShowing = (): Showing | null =>
  useSyncExternalStore((l) => { listeners.add(l); return () => { listeners.delete(l); }; }, () => showing, () => null);
export function closeGift(): void { show(null); }

function shownTo(): string[] {
  try {
    const kept: unknown = JSON.parse(localStorage.getItem(KEY) ?? "[]");
    return Array.isArray(kept) ? kept.filter((k) => typeof k === "string") : [];
  } catch {
    return [];
  }
}
function keepShown(who: string, on: boolean): void {
  const others = shownTo().filter((k) => k !== who);
  try {
    localStorage.setItem(KEY, JSON.stringify(on ? [...others, who] : others));
  } catch {
    /* storage blocked: the server's word is the only one */
  }
}

/** Whether this device showed `user` the gift and the server has not heard yet. */
export function shownHere(user: AuthUser): boolean {
  const who = lookAccount(user) ?? "";
  return here.has(who) || shownTo().includes(who);
}

/** Tells the server the gift was shown; one it does not hear is told again at the next visit. */
export async function tellShown(user: AuthUser): Promise<void> {
  const who = lookAccount(user) ?? "";
  const heard = await fetch("/api/store/gift-seen", { method: "POST" }).then((r) => r.status === 200, () => false);
  if (!heard) return;
  await refreshAccount();
  keepShown(who, false);
}

/** Shows `user` the gift, once (`GiftAsk` then tells the server). */
export function showGift(user: AuthUser): void {
  const who = lookAccount(user) ?? "";
  finished = false;
  here.add(who);
  keepShown(who, true);
  show("gift");
}

/** Plays it again for an account the server lets look ahead (`gift_preview`): nothing is told or kept. */
export function previewGift(): void { show("preview"); }

/** A new visit: what this page knows of its own goes (tests). */
export function forgetVisit(): void { here.clear(); finished = false; showing = null; }
