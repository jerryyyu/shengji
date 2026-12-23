// Whether a tap on a board, a page or the gift is heard: the server's word (`BOARD_SOUNDS`), for
// the account or for everyone. The app's bundled page has no server to ask, and a
// failed read is no answer: both take the last sure one this device was given.
// The bundled page of an app that was never given one is heard: the switch is
// on for everyone, and no server has said otherwise.
import { useEffect, useState } from "react";
import { besideNow, fetchBeside, isMuted, playBeside, startBeside, subscribeMuted } from "../../audio";
import { useAuth } from "../../auth";
import type { AuthState } from "../../auth";
import { bundledPage } from "../../bundledPage";
import { keptChoice } from "../../companion/kept";
import { readyAppSounds } from "../../pageSound";
import { useMuted } from "../../useMuted";
import { setSoundHost } from "./host";
import { whenIdle } from "./idle";

const [ON, OFF] = ["on", "off"];
const kept = keptChoice("shengji.boardSounds", (raw) => (raw === ON || raw === OFF ? raw : ""));

const AUDIO = { besideNow, fetchBeside, isMuted, playBeside, startBeside, subscribeMuted };

/** What the server said of this viewer; null where it has given no sure answer. */
function answerIn(state: AuthState): boolean | null {
  if (bundledPage()) return null;
  if (state.sounds === true) return true;
  if (state.status === "loading" || state.status === "error") return null;
  if (state.status === "in") return state.user?.features?.sounds === true;
  return state.accountUnread === true ? null : false;
}

/** Reads what the device kept, before the first render (`main.tsx`). */
export const loadBoardSounds = kept.load;

/** What the bundled page goes by: on, or never given an answer, by the native
 *  store's own word. A store that did not answer may hold an off, so it is silent. */
function bundledOn(): boolean {
  const said = kept.heard();
  return said === ON || (said === null && kept.value() !== OFF);
}

/** The server's answer now, else the last sure one this device was given; with none ever, off. */
function useSoundsOn(): boolean {
  const answer = answerIn(useAuth());
  const [, readAgain] = useState(0);
  useEffect(() => {
    let here = true;
    // a native read may land long after the first render stopped waiting for it
    void kept.read().then(() => { if (here) readAgain((n) => n + 1); });
    return () => { here = false; };
  }, []);
  useEffect(() => {
    // written every time: this origin's copy does not say what the native store holds
    if (answer !== null) kept.remember(answer ? ON : OFF);
  }, [answer]);
  return answer ?? (bundledPage() ? bundledOn() : kept.value() === ON);
}

/** Lets the boards, the pages and the gift be heard while this viewer's are: the
 *  page calls it once. The pages' own file is fetched once it is idle, with Sound on. */
export function useBoardSounds(): void {
  const on = useSoundsOn();
  const [muted] = useMuted();
  useEffect(() => { setSoundHost(on ? AUDIO : null); }, [on]);
  useEffect(() => (on && !muted ? whenIdle(readyAppSounds) : undefined), [on, muted]);
}
