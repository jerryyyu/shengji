// Which screen the iOS app's player took a screenshot of, as one telemetry
// event. The shell says only that a screenshot was taken; the page answers
// with an enum read off the app's own view state, never the image or any
// text on it. A browser cannot tell, and an app without the native half
// stays silent, so neither sends anything. Offline and nearby pages collect
// no telemetry, so a screenshot there is not counted.
import type { GamesRoute } from "./replay/route";
import type { HomeRoute } from "./home/route";
import type { GameState } from "./protocol";
import { onScreenshot } from "./native";
import { telemetry } from "./telemetry";
import type { ScreenshotScreen } from "./telemetry";

/** What App draws, in the order it decides it. */
export interface View {
  /** Support, Privacy or Terms is up. */
  info: boolean;
  howto: boolean;
  games: GamesRoute | null;
  home: HomeRoute | null;
  watching: boolean;
  game: Pick<GameState, "phase" | "round_result"> | null;
  /** The Play tab holds a table that has no game yet. */
  waiting: boolean;
}

export function screenshotScreen(v: View): ScreenshotScreen {
  if (v.info) return "other";
  if (v.howto) return "howto";
  if (v.games) return v.games.page === "replay" ? "replay" : "games";
  if (v.home) return tabScreen(v.home);
  if (v.watching) return "spectating";
  if (v.game) return tableScreen(v.game);
  return v.waiting ? "waiting_table" : "home";
}

function tabScreen(home: HomeRoute): ScreenshotScreen {
  if (home.tab !== "me") return home.tab;
  return home.section === "games" ? "games" : "me";
}

function tableScreen(game: Pick<GameState, "phase" | "round_result">): ScreenshotScreen {
  switch (game.phase) {
    case "deal":
    case "declare":
      return "dealing";
    case "bury":
    case "play":
      return "in_play";
    case "round_end":
      return game.round_result?.point_scored ? "match_result" : "round_result";
  }
}

/** Several shots of one screen this close together count once. */
export const SAME_SCREEN_MS = 5000;

/** Count each screenshot on the screen `current` names; returns the stop. */
export function countScreenshots(current: () => ScreenshotScreen): () => void {
  const last = new Map<ScreenshotScreen, number>();
  return onScreenshot(() => {
    const screen = current();
    const at = performance.now();
    if (at - (last.get(screen) ?? -Infinity) < SAME_SCREEN_MS) return;
    last.set(screen, at);
    telemetry.screenshot(screen);
  });
}
