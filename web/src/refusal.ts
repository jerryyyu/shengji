import { t, type MessageKey } from "./i18n";

/** A server refusal as the player's line: the status, and any reason the
 *  server gave, go to the console for a support look, never into the line. */
export function failed(key: MessageKey, status: number, reason?: unknown): Error {
  console.warn(`${key}: HTTP ${status}${typeof reason === "string" && reason ? ` (${reason})` : ""}`);
  return new Error(t(key));
}
