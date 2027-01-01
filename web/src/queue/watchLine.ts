// What the Play tab's line under Play says, and which mode its tap watches.
import { t } from "../i18n";
import type { MessageKey } from "../i18n";
import { canWatch } from "../watch/store";
import type { QueueMode } from "./messages";
import type { Presence } from "./store";

const PLAYING: Record<QueueMode, MessageKey> = {
  ranked: "queue.presence.playingRanked", casual: "queue.presence.playingCasual",
};

/** `live`: people are playing where a tap can watch them; else a replay. */
export interface WatchLine { text: string; mode: QueueMode; live: boolean }

/** The people playing at tables that can be watched, in the chosen mode, or
 *  in the other one (named, with the switch left alone) when only it has
 *  any; with no live table and a replay to show, the replay. Else null, and
 *  the line says nothing: there is nothing to watch, or a live table whose
 *  people were not counted (an older server; ours counts the person every
 *  such table has), where a tap would open that table and not a replay. */
export function watchLine(p: Presence | null, chosen: QueueMode): WatchLine | null {
  if (!canWatch(p)) return null;
  const people = { ranked: p?.playing_ranked ?? 0, casual: p?.playing_casual ?? 0 };
  const other: QueueMode = chosen === "ranked" ? "casual" : "ranked";
  const mode = [chosen, other].find((m) => people[m] > 0);
  if (mode !== undefined) return { text: t(PLAYING[mode], { n: people[mode] }), mode, live: true };
  return p?.watch === 0 ? { text: t("watch.rerunLink"), mode: chosen, live: false } : null;
}
