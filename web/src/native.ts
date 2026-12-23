// The iOS shell's bridge, used only inside the Capacitor app.
//
// The app's WebView loads the live site, and Capacitor injects
// `window.Capacitor` into that page, so nothing here imports a Capacitor
// package: in a browser `window.Capacitor` is absent and every export is a
// no-op. The native plugins are reached by name through the injected bridge.
//
// Orientation is decided by the window's size, not the device: a phone-sized
// window (a phone, or a foldable folded) keeps the lobby in portrait and the
// game in landscape (either side); a larger window (an iPad, a foldable
// unfolded) is never locked. The decision is taken again when the window
// changes size, as on a fold or an unfold.

import { scrollActiveTabToTop } from "./home/session";

export type ScreenKind = "lobby" | "game";
export type HapticKind = "select" | "turn" | "clock" | "declare" | "won" | "game" | "error" | "refresh" | "tab" | "sheet" | "board" | "page" | "start";

interface PluginProxy {
  [method: string]: ((opts?: Record<string, unknown>) => Promise<unknown>) | undefined;
}

interface CapacitorGlobal {
  isNativePlatform?: () => boolean;
  isPluginAvailable?: (name: string) => boolean;
  registerPlugin?: (name: string) => PluginProxy;
  Plugins?: Record<string, PluginProxy | undefined>;
}

function capacitor(): CapacitorGlobal | null {
  if (typeof window === "undefined") return null;
  return (window as unknown as { Capacitor?: CapacitorGlobal }).Capacitor ?? null;
}

export function isNative(): boolean {
  try {
    return capacitor()?.isNativePlatform?.() === true;
  } catch {
    return false;
  }
}

const plugins = new Map<string, PluginProxy | null>();

function plugin(name: string): PluginProxy | null {
  if (!isNative()) return null;
  if (plugins.has(name)) return plugins.get(name)!;
  const cap = capacitor()!;
  let found: PluginProxy | null = null;
  try {
    found = cap.registerPlugin?.(name) ?? cap.Plugins?.[name] ?? null;
  } catch {
    found = cap.Plugins?.[name] ?? null;
  }
  plugins.set(name, found);
  return found;
}

/** Calls a plugin method; any failure (an older shell without the plugin,
 *  a rejected call) is swallowed, because none of these are load-bearing. */
async function call(name: string, method: string, opts?: Record<string, unknown>): Promise<unknown> {
  const fn = plugin(name)?.[method];
  if (typeof fn !== "function") return undefined;
  try {
    return await fn(opts);
  } catch {
    return undefined;
  }
}

let idiom: Promise<string | null> | null = null;

/** The device idiom the app's shell reports ("phone", "pad"), or null in a
 *  browser or a shell that does not say. */
export function deviceIdiom(): Promise<string | null> {
  if (!isNative()) return Promise.resolve(null);
  idiom ??= call("ShengjiShell", "idiom").then((r) => {
    const value = (r as { idiom?: unknown } | undefined)?.idiom;
    return typeof value === "string" ? value : null;
  });
  return idiom;
}

/** A window whose shorter side is under this many CSS pixels (points in the
 *  app's WebView) is phone-sized. The shorter side does not change when the
 *  window turns, so a lock never undoes itself. */
export const PHONE_WINDOW_SHORT_SIDE = 600;

export type OrientationLock = "landscape" | "portrait" | "free";

/** The orientation a screen takes in a window of this size: a phone-sized
 *  window locks the table to landscape and the lobby to portrait; a larger
 *  one turns freely. Null when the size is not known yet (zero). */
export function orientationLockFor(screen: ScreenKind, width: number, height: number): OrientationLock | null {
  if (!(width > 0 && height > 0)) return null;
  if (Math.min(width, height) >= PHONE_WINDOW_SHORT_SIDE) return "free";
  return screen === "game" ? "landscape" : "portrait";
}

let lockScreen: ScreenKind | null = null;
let lastLock: OrientationLock | null = null;
let lockListening = false;

let keyboardUp = false;

/** Applies the lock the current screen and window size call for. While a
 *  keyboard with height is up the WebView is only the space above it, which
 *  is not the window's size, so the lock waits for the keyboard to go away.
 *  Nothing was locked before the first lock, so a first "free" sends nothing. */
async function applyLock(): Promise<void> {
  if (lockScreen === null || keyboardUp) return;
  const lock = orientationLockFor(lockScreen, window.innerWidth, window.innerHeight);
  if (lock === null || lock === lastLock) return;
  const first = lastLock === null;
  lastLock = lock;
  if (lock === "landscape") {
    // The ScreenOrientation plugin's "landscape" is one side only; the shell's
    // own method allows both, so the table turns with the phone.
    await call("ShengjiShell", "lockOrientation", { orientation: "landscape" });
  } else if (lock === "portrait") {
    await call("ScreenOrientation", "lock", { orientation: "portrait" });
  } else if (!first) {
    await call("ShengjiShell", "lockOrientation", { orientation: "any" });
  }
}

const onLockResize = () => { void applyLock(); };
/** A zero-height change (the QuickType bar alone) shrinks nothing, so it
 *  does not hold the lock; the Keyboard plugin puts the height on the event. */
const onLockKeyboardShow = (e: Event) => {
  const height = (e as Event & { keyboardHeight?: unknown }).keyboardHeight;
  keyboardUp = !(typeof height === "number" && height <= 0);
};
/** As the keyboard starts to go the WebView may still be its shrunk size, so
 *  the lock is only released to the next resize; once it has gone, which may
 *  bring no resize at all, the latest screen's lock is applied. */
const onLockKeyboardWillHide = () => { keyboardUp = false; };
const onLockKeyboardDidHide = () => {
  keyboardUp = false;
  void applyLock();
};
const LOCK_KEYBOARD_EVENTS: [string, (e: Event) => void][] = [
  ["keyboardWillShow", onLockKeyboardShow],
  ["keyboardWillHide", onLockKeyboardWillHide],
  ["keyboardDidHide", onLockKeyboardDidHide],
];

/** Lobby screens portrait, the table landscape (both sides), in a
 *  phone-sized window only; see orientationLockFor. */
export async function lockFor(screen: ScreenKind): Promise<void> {
  if (!isNative()) return;
  lockScreen = screen;
  if (!lockListening) {
    lockListening = true;
    window.addEventListener("resize", onLockResize);
    for (const [name, fn] of LOCK_KEYBOARD_EVENTS) window.addEventListener(name, fn);
  }
  await applyLock();
}

/** The kind of haptic each event plays (UIKit feedback generators). A round
 *  is about 25 turns, so only rare or decisive moments get one: your turn
 *  arriving (light), five seconds left on your move timer (light), a declare chance (medium, it is racing), your team
 *  winning the round (success), your team winning the whole game (success,
 *  then a medium impact: `GAME_WON_FOLLOW`) and a refused action (error). A card select
 *  and a page opened by a tap are selection ticks; your own play and a won trick are silent. A pull to
 *  refresh ticks lightly as it passes the point where letting go reloads,
 *  a swipe that lands on the next home tab ticks lightly too, and so does a
 *  sheet dragged down past the point where letting go dismisses it, and a
 *  tap a table board's widget or a companion in the Collection answers, and
 *  Play and Start. */
export function hapticCall(kind: HapticKind): { method: string; opts?: Record<string, unknown> } {
  switch (kind) {
    case "page":
    case "select": return { method: "selectionChanged" };
    case "turn":
    case "clock":
    case "refresh":
    case "tab":
    case "sheet":
    case "start":
    case "board": return { method: "impact", opts: { style: "LIGHT" } };
    case "declare": return { method: "impact", opts: { style: "MEDIUM" } };
    case "won":
    case "game": return { method: "notification", opts: { type: "SUCCESS" } };
    case "error": return { method: "notification", opts: { type: "ERROR" } };
  }
}

const HAPTICS_KEY = "shengji.haptics";

function storedHaptics(): boolean {
  try {
    return localStorage.getItem(HAPTICS_KEY) !== "0"; // default: on
  } catch {
    return true;
  }
}

let hapticsOn = storedHaptics();
const hapticsListeners = new Set<(on: boolean) => void>();

/** Whether haptics play: the Me tab's Haptics switch, kept in localStorage
 *  beside the sound setting. Off makes `haptic()` a no-op everywhere. */
export function hapticsEnabled(): boolean {
  return hapticsOn;
}

export function setHapticsEnabled(on: boolean): void {
  hapticsOn = on;
  try {
    localStorage.setItem(HAPTICS_KEY, on ? "1" : "0");
  } catch {
    /* storage blocked; the choice holds for this session */
  }
  for (const cb of hapticsListeners) cb(on);
}

export function subscribeHaptics(cb: (on: boolean) => void): () => void {
  hapticsListeners.add(cb);
  return () => { hapticsListeners.delete(cb); };
}

/** A won game's second beat, after its success tap: heavier and distinct
 *  from a won round's, which is the success tap alone. */
export const GAME_WON_FOLLOW = { method: "impact", opts: { style: "MEDIUM" }, afterMs: 180 } as const;

let selectionPrimed = false;

export function haptic(kind: HapticKind): void {
  if (!hapticsOn || !isNative()) return;
  const { method, opts } = hapticCall(kind);
  if (method === "selectionChanged" && !selectionPrimed) {
    // The selection generator exists only between selectionStart and
    // selectionEnd; keep one open for the session.
    selectionPrimed = true;
    void call("Haptics", "selectionStart").then(() => call("Haptics", method, opts));
    return;
  }
  void call("Haptics", method, opts);
  if (kind === "game") {
    window.setTimeout(() => {
      if (hapticsOn) void call("Haptics", GAME_WON_FOLLOW.method, GAME_WON_FOLLOW.opts);
    }, GAME_WON_FOLLOW.afterMs);
  }
}

let lastBackGesture: boolean | null = null;

/** The shell's edge swipe back and forward through the WebView's history:
 *  on everywhere but the table, where a stray swipe would cover a live game
 *  with an earlier page. A shell without the method keeps its default. */
export async function setBackGesture(enabled: boolean): Promise<void> {
  if (!isNative() || lastBackGesture === enabled) return;
  lastBackGesture = enabled;
  await call("ShengjiShell", "setBackGesture", { enabled });
}

let lastGameMode: boolean | null = null;

/** At the table: the screen stays awake, the bottom edge defers the home
 *  gesture (a card drag near it needs a second swipe to leave) and the home
 *  indicator hides; away from it all three are the system's again. Any
 *  device, since an iPad has the same edge and indicator. */
export async function setGameMode(on: boolean): Promise<void> {
  if (!isNative() || lastGameMode === on) return;
  lastGameMode = on;
  await Promise.all([
    call("ShengjiShell", "setGameMode", { on }),
    call("SystemBars", on ? "hide" : "show", { bar: "NavigationBar" }),
  ]);
}

/** Set on <body> while the keyboard is up, so the tab bar steps aside. */
export const KEYBOARD_OPEN_CLASS = "keyboard-open";
/** The shell dispatches this on window when the status bar is tapped. */
export const STATUS_TAP_EVENT = "statusTap";
/** The shell dispatches this on window after the player takes a screenshot; it carries nothing. */
export const SCREENSHOT_EVENT = "screenshotTaken";

/** Hear each screenshot taken in the app; never called in a browser. Returns the stop. */
export function onScreenshot(fn: () => void): () => void {
  if (!isNative()) return () => {};
  window.addEventListener(SCREENSHOT_EVENT, fn);
  return () => window.removeEventListener(SCREENSHOT_EVENT, fn);
}

const onKeyboardShow = () => document.body.classList.add(KEYBOARD_OPEN_CLASS);
const onKeyboardHide = () => document.body.classList.remove(KEYBOARD_OPEN_CLASS);
/** The WebView shrinks only after the keyboard has risen, too late for
 *  WebKit's own scroll to the focused field, so the field is brought into
 *  view again once the page has its new height. */
const revealFocused = () => {
  if (!document.body.classList.contains(KEYBOARD_OPEN_CLASS)) return;
  const el = document.activeElement;
  if (el instanceof HTMLElement && el !== document.body) el.scrollIntoView?.({ block: "center" });
};
/** A tab page with remembered scroll answers scrollActiveTabToTop; any other
 *  scrolled screen (the Play lobby, a room) is scrolled up here. */
const onStatusTap = () => {
  scrollActiveTabToTop();
  for (const el of document.querySelectorAll<HTMLElement>(".screen")) {
    if (el.scrollTop > 0) el.scrollTo?.({ top: 0, behavior: "smooth" });
  }
};
/** Text fields and the controls a tap should reach with the keyboard still
 *  up; a tap anywhere else puts the keyboard away. */
const KEEPS_KEYBOARD = "input, textarea, select, button, a, label, [contenteditable], [role=button], [role=switch]";
/** The shell hides the keyboard's Done bar, and WebKit keeps a field focused
 *  when the tap lands on plain page, so that tap blurs the field itself. */
const onTapAway = (e: PointerEvent) => {
  const el = document.activeElement;
  if (!(el instanceof HTMLElement) || !el.matches("input, textarea, [contenteditable]")) return;
  const target = e.target;
  if (target instanceof Element && target.closest(KEEPS_KEYBOARD)) return;
  el.blur();
};
let shellStarted = false;

/** Startup wiring for the app: no web Previous/Next/Done bar over the
 *  keyboard, the keyboard-open class from the Keyboard plugin's window events,
 *  the focused field kept in view as the page shrinks, a tap on plain page
 *  putting the keyboard away, and a status-bar tap scrolling the active tab
 *  to the top. */
export function startShell(): void {
  if (shellStarted || !isNative()) return;
  shellStarted = true;
  void call("Keyboard", "setAccessoryBarVisible", { isVisible: false });
  window.addEventListener("keyboardWillShow", onKeyboardShow);
  window.addEventListener("keyboardWillHide", onKeyboardHide);
  window.addEventListener("resize", revealFocused);
  window.addEventListener(STATUS_TAP_EVENT, onStatusTap);
  document.addEventListener("pointerdown", onTapAway, true);
}

let splashHidden = false;

/** Fades the launch splash out once the first screen has painted. */
export function hideSplash(): void {
  if (splashHidden || !isNative()) return;
  splashHidden = true;
  void call("SplashScreen", "hide", { fadeOutDuration: 200 });
}

/** The embedded release bot (ShengjiBot): `start` builds it once, in the
 *  background, and resolves to its identity; `decide` takes a request as JSON
 *  text and resolves to the response's JSON text. Both reject on any failure,
 *  since the caller falls back per decision. Null outside the app, and in an
 *  app build without the plugin. */
export interface NativeBot {
  start(): Promise<unknown>;
  decide(request: string): Promise<string>;
}

export function nativeBot(): NativeBot | null {
  const p = plugin("ShengjiBot");
  const start = p?.start;
  const decide = p?.decide;
  if (typeof start !== "function" || typeof decide !== "function") return null;
  return {
    start: () => start({}),
    decide: async (request) => {
      const out = (await decide({ request })) as { response?: unknown } | undefined;
      if (typeof out?.response !== "string") throw new Error("ShengjiBot.decide: no response");
      return out.response;
    },
  };
}

/** Whether the app binary registered the native plugin `name`. A shell
 *  whose bridge cannot say is taken at its word that it might have it. */
export function pluginAvailable(name: string): boolean {
  if (!isNative()) return false;
  try {
    const has = capacitor()?.isPluginAvailable;
    return typeof has === "function" ? has(name) === true : true;
  } catch {
    return false;
  }
}

/** The nearby link plugin (ShengjiNearby), untyped; null outside the app and
 *  in a binary that does not register it. offline/server/nearby/native.ts wraps it. */
export function nearbyPluginProxy(): unknown {
  return plugin("ShengjiNearby");
}

/** Test hook: forget cached plugin lookups and state. */
export function resetNativeForTests(): void {
  plugins.clear();
  idiom = null;
  lockScreen = null;
  lastLock = null;
  keyboardUp = false;
  if (lockListening) {
    window.removeEventListener("resize", onLockResize);
    for (const [name, fn] of LOCK_KEYBOARD_EVENTS) window.removeEventListener(name, fn);
    lockListening = false;
  }
  selectionPrimed = false;
  hapticsOn = storedHaptics();
  splashHidden = false;
  lastBackGesture = null;
  lastGameMode = null;
  if (shellStarted) {
    window.removeEventListener("keyboardWillShow", onKeyboardShow);
    window.removeEventListener("keyboardWillHide", onKeyboardHide);
    window.removeEventListener("resize", revealFocused);
    window.removeEventListener(STATUS_TAP_EVENT, onStatusTap);
    document.removeEventListener("pointerdown", onTapAway, true);
    shellStarted = false;
  }
  document.body.classList.remove(KEYBOARD_OPEN_CLASS);
}
