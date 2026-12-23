import { t, type MessageKey } from "./i18n";
import type { SigninWhy } from "./telemetry";

/** A server refusal as the player's line: the status, and any reason the
 *  server gave, go to the console for a support look, never into the line. */
export function failed(key: MessageKey, status: number, reason?: unknown): Error {
  console.warn(`${key}: HTTP ${status}${typeof reason === "string" && reason ? ` (${reason})` : ""}`);
  return new Error(t(key));
}

/** A provider sign-in that failed: the player's line, and the fixed word its
 *  usage event carries in place of any message. */
export class SignInError extends Error {
  why: SigninWhy;

  constructor(why: SigninWhy, line: string) {
    super(line);
    this.why = why;
  }
}

/** A provider sign-in's request that got no answer. */
export const signInOffline = (): never => { throw new SignInError("no_connection", t("me.noConnection")); };
