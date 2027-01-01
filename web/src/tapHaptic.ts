// The tick of moving about in the app: a page opened, and Play or Start
// pressed. Each answers the tap being handled right now, once, so a page that
// changes by itself (a load, a redirect, a server's word, back by the
// browser's button or the phone's swipe) gives none.
import { haptic } from "./native";

const TAPS: ReadonlySet<string> = new Set(["click", "touchend", "pointerup", "keydown", "keyup"]);
/** The taps that have had their haptic. */
const felt = new WeakSet<Event>();

/** The tap the page is answering at this moment, unless it has had its haptic; after an `await` there is none. */
function takeTap(): boolean {
  const now = typeof window === "undefined" ? undefined : window.event;
  if (!now || !TAPS.has(now.type) || felt.has(now)) return false;
  felt.add(now);
  return true;
}

/** A page has just opened, or another tab. Not for going back, nor for a step within a page. */
export function pageOpened(): void { if (takeTap()) haptic("page"); }

/** Play or Start was pressed. The page it leads to then gives no tick of its own. */
export function startPressed(): void { if (takeTap()) haptic("start"); }

/** The tap being answered (a swipe's end) has had a haptic of another kind. */
export function hapticGiven(): void { takeTap(); }
