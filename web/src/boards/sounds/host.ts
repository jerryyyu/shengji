// The page's audio, handed to the boards while their sounds are on. A board
// loads after the page does; importing audio.ts or the account from here
// would split the page's own first files into more, for every player.
import type { Beside } from "../../audio";

export interface SoundHost {
  besideNow: () => AudioContext | null;
  startBeside: (node: AudioScheduledSourceNode, durationMs: number, how: { start: () => void; onFree: () => void; last: boolean }) => void;
  fetchBeside: (url: string) => Promise<AudioBuffer>;
  isMuted: () => boolean;
  subscribeMuted: (cb: (muted: boolean) => void) => () => void;
  playBeside: (b: Beside) => void;
}

let host: SoundHost | null = null;
const listeners = new Set<() => void>();

/** Null while nothing but the voice makes a sound for this viewer. */
export const soundHost = (): SoundHost | null => host;

export function setSoundHost(next: SoundHost | null): void {
  if (next === host) return;
  host = next;
  for (const cb of listeners) cb();
}

export function onSoundHost(cb: () => void): () => void {
  listeners.add(cb);
  return () => { listeners.delete(cb); };
}
