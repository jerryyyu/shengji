// Whether a tap on a board is heard: the server's word (`BOARD_SOUNDS`), for
// the account or for everyone. The app's bundled page has no server to ask, so
// it takes the last word this device was given.
import { useEffect, useState } from "react";
import { besideNow, fetchSound, isMuted, playBeside, subscribeMuted } from "../../audio";
import { useAuth } from "../../auth";
import type { AuthState } from "../../auth";
import { bundledPage } from "../../bundledPage";
import { keptChoice } from "../../companion/kept";
import { setSoundHost } from "./host";

const ON = "on";
const kept = keptChoice("shengji.boardSounds", (raw) => (raw === ON ? ON : ""));

const AUDIO = { besideNow, fetchSound, isMuted, playBeside, subscribeMuted };

const said = (state: AuthState): boolean => state.sounds === true || (state.status === "in" && state.user?.features?.sounds === true);

function useSoundsOn(): boolean {
  const auth = useAuth();
  const offline = bundledPage();
  const [, readAgain] = useState(0);
  const on = said(auth);
  const { status } = auth;
  useEffect(() => {
    if (offline) { void kept.load()?.then(() => readAgain((n) => n + 1)); return; }
    // "loading" and "error" are no word at all
    if (status === "loading" || status === "error") return;
    if (on) { if (kept.value() !== ON) kept.remember(ON); } else if (!kept.empty()) kept.forget();
  }, [offline, status, on]);
  return offline ? kept.value() === ON : on;
}

/** Lets the boards be heard while this viewer's are: the page calls it once. */
export function useBoardSounds(): void {
  const on = useSoundsOn();
  useEffect(() => { setSoundHost(on ? AUDIO : null); }, [on]);
}
