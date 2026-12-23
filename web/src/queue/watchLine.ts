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
 *  any; with nobody, a replay. Null when there is nothing to watch: then the
 *  line says nothing, since people at tables not yet watchable are unknown
 *  to it. A server that sends no count by mode offers the replay's words. */
export function watchLine(p: Presence | null, chosen: QueueMode): WatchLine | null {
  if (!canWatch(p)) return null;
  const people = { ranked: p?.playing_ranked ?? 0, casual: p?.playing_casual ?? 0 };
  const other: QueueMode = chosen === "ranked" ? "casual" : "ranked";
  const mode = [chosen, other].find((m) => people[m] > 0);
  return mode === undefined ? { text: t("watch.rerunLink"), mode: chosen, live: false }
    : { text: t(PLAYING[mode], { n: people[mode] }), mode, live: true };
}
