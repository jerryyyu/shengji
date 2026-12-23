// The sound of moving about the app: a page opened, and Play or Start pressed.
// Both answer the tap being handled right now, once each, so a page that
// changes by itself (a load, a redirect, a server's word, back by the
// browser's button or the phone's swipe) is silent. Switched with the boards'
// sounds: with no sound host there is no sound and no haptic.
import { soundHost } from "./boards/sounds/host";
import { haptic } from "./native";

type Player = typeof import("./boards/sounds/player");
let player: Player | null = null;

/** Fetches the player and the file, ahead of the first tap. */
export function readyAppSounds(): void {
  import("./boards/sounds/player").then((p) => {
    player = p;
    void p.loadSounds("app");
  }).catch(() => { /* silence */ });
}

const TAPS: ReadonlySet<string> = new Set(["click", "touchend", "pointerup", "keydown", "keyup"]);
/** The taps that have had their sound. */
const heard = new WeakSet<Event>();
/** The one that already had a haptic of its own. */
let felt: Event | null = null;

/** The tap the page is answering at this moment; after an `await` there is none. */
function tapNow(): Event | null {
  const now = typeof window === "undefined" ? undefined : window.event;
  return now && TAPS.has(now.type) ? now : null;
}

/** Plays `when` for the tap being answered, unless it has had a sound; the tap, if so. */
function answer(when: "page" | "start"): Event | null {
  const tap = soundHost() ? tapNow() : null;
  if (!tap || heard.has(tap)) return null;
  heard.add(tap);
  player?.playSound("app", when);
  return tap;
}

/** A page has just opened, or another tab. Not for going back, nor for a step within a page. */
export function pageOpened(): void {
  const tap = answer("page");
  if (tap && tap !== felt) haptic("page");
}

/** Play or Start was pressed. The page it leads to then has no sound of its own. */
export function startPressed(): void { if (answer("start")) haptic("start"); }

/** The tap being answered (a swipe's end) has had its haptic. */
export function hapticGiven(): void { felt = tapNow(); }
