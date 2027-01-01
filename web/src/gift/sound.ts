// What is heard as the gift opens: each part at the moment its own move is
// drawn at (`HEARD` in opening.ts), so it follows a redrawn opening.
import { hushSounds, loadSounds, playSound } from "../boards/sounds/player";
import { HEARD, HEARD_STILL } from "./opening";

/** How long before its moment a part is handed to the player, which starts it to the sample. */
const AHEAD_MS = 60;

/** Fetches the gift's sound while the letter is read. */
export const loadGiftSound = (): void => { void loadSounds("gift"); };

/** The opening starts now. The answer stops what is heard and what is still to come. */
export function openingHeard(still: boolean): () => void {
  const from = performance.now();
  const parts = Object.entries(still ? HEARD_STILL : HEARD).map(([part, at]) => (
    setTimeout(() => { playSound("gift", part, from + at - performance.now()); }, Math.max(0, at - AHEAD_MS))));
  return () => {
    for (const part of parts) clearTimeout(part);
    hushSounds();
  };
}
