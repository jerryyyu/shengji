// Whether this app is too old: the server names the version to update to
// (`app_update` in /api/auth/config, set by hand once every country's App Store
// has it), and the page compares it with the app it runs in. A website, an app
// on that version or a newer one (TestFlight's), and an iPhone that cannot
// install it are asked nothing.
import { appVersion, versionBefore } from "./reviewPrompt";

export interface AppUpdate {
  /** The version to update to. */
  to: string;
  /** The oldest iOS it installs on. */
  ios: string;
  /** The least version that still works. */
  least?: string;
}

/** An old app names no version of its own: every one up to 1.0.1. */
const UNNAMED = "1.0.1";
/** Every version so far installs on it, so an app that is here has at least this. */
const OLDEST_IOS = "15.0";
export const LATER_KEY = "shengji.updateLater";
/** × puts the row away for this long. */
export const LATER_MS = 7 * 24 * 60 * 60 * 1000;

const VERSION = /^\d{1,4}\.\d{1,4}(\.\d{1,4})?$/;

export function parseUpdate(raw: unknown): AppUpdate | undefined {
  const { to, ios, least } = (raw ?? {}) as Record<string, unknown>;
  const version = (v: unknown): v is string => typeof v === "string" && VERSION.test(v);
  if (!version(to) || !version(ios)) return undefined;
  return { to, ios, ...(version(least) ? { least } : {}) };
}

/** The iOS a User-Agent names; an iPad's names none, as it says it is a Mac. */
export function iosVersion(userAgent: string): string | null {
  const m = /\bOS (\d{1,2})_(\d{1,2})(?:_\d+)? like Mac OS X/.exec(userAgent);
  return m ? `${m[1]}.${m[2]}` : null;
}

/** What to ask of the app with this User-Agent: "ready" may be put off,
 *  "needed" may not. */
export function updateAsk(update: AppUpdate | undefined, native: boolean, userAgent: string): "ready" | "needed" | null {
  if (!update || !native) return null;
  const mine = appVersion(userAgent) ?? UNNAMED;
  if (!versionBefore(mine, update.to)) return null;
  if (versionBefore(iosVersion(userAgent) ?? OLDEST_IOS, update.ios)) return null;
  return update.least !== undefined && versionBefore(mine, update.least) ? "needed" : "ready";
}

/** Whether the row was put away less than LATER_MS ago. */
export function putOff(now: number): boolean {
  try {
    const since = now - Number(localStorage.getItem(LATER_KEY) ?? NaN);
    return since >= 0 && since < LATER_MS;
  } catch {
    return false;
  }
}

export function putOffNow(now: number): void {
  try {
    localStorage.setItem(LATER_KEY, String(now));
  } catch {
    /* no storage: it is away until the page loads again */
  }
}
