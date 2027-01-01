/** True for the app's bundled page, which has no game server of its own: it
 *  goes online only by loading the live site. */
export function bundledPage(): boolean {
  return typeof location !== "undefined" && location.protocol === "capacitor:";
}
