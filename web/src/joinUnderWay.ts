import { useCodes } from "./codeJoin";
import { useNearbyJoinView } from "./nearbyGate";
import type { NearbyJoin } from "./nearbyJoin";
import { useQueue } from "./queue/store";
import { useWatching } from "./watch/store";

/** The nearby table whose panel is up: a code still looked for, or its Join.
 *  One refused the local network is said in the code box, with no panel. */
export function useNearbyPanel(): NearbyJoin | null {
  const view = useNearbyJoinView();
  return view !== null && view.step !== "denied" ? view : null;
}

/** Whether this player is on the way to a table though not at one yet: a code
 *  typed or followed, from its first look to its seat; a nearby one; Play, a
 *  Duo or an offered seat asked for; a game of theirs on another device; or a
 *  table opened to watch. An ask of the page's own waits for it to end. */
export function useJoinUnderWay(): boolean {
  const code = useCodes();
  const nearby = useNearbyPanel();
  const { pending, inGame } = useQueue();
  const watching = useWatching();
  return code !== null || nearby !== null || pending !== null || inGame !== null || watching !== null;
}
