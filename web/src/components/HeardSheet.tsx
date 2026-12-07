import { useEffect, useId, useRef, useState } from "react";
import { useAuth } from "../auth";
import { closeHeard, heardOptions, heardAsked, heardDue, openHeard, useHeardOpen, type HeardSource } from "../heardFrom";
import { useT } from "../i18n";
import { lastInputModality, trackInputModality } from "../inputModality";
import { useModalHost } from "../modalHosts";
import { isNative } from "../native";
import { tapHandlers } from "../tap";
import { automated, telemetry } from "../telemetry";
import { playedBefore } from "../telemetryStamps";

trackInputModality();

const LABEL = {
  red: "home.heardRed", tiktok: "home.heardTiktok", app_store: "home.heardAppStore",
  web_search: "home.heardWebSearch",
  friend: "home.heardFriend", other: "home.heardOther",
} as const;

/** How long the Play tab stays calm before the ask rises over it: the page
 *  has settled, and a tap already on its way to Play goes first. */
export const HEARD_DELAY_MS = 800;

function modalOpen(): boolean {
  return document.querySelector("[aria-modal='true']") !== null;
}

/** Mounted once by App: opens the ask at its moment (heardFrom.ts) and draws
 *  it while open. `calm` is the Play tab with no table, queue or link ask. */
export function HeardAsk({ calm }: { calm: boolean }) {
  const isOpen = useHeardOpen();
  const account = useAuth();
  const rounds = account.status === "in" ? account.user?.rounds_played ?? null : null;
  useEffect(() => {
    // once this device was asked, nothing here watches the page again
    if (!calm || heardAsked()) return;
    let timer: ReturnType<typeof setTimeout> | null = null;
    // Each change to the page while Play is calm starts the delay again once
    // no sheet is open, so a sheet that was open when the delay ran out
    // (the identity sheet, a queue sheet) hands the moment on when it closes.
    const arm = () => {
      if (timer !== null) clearTimeout(timer);
      timer = null;
      if (modalOpen()) return;
      timer = setTimeout(() => {
        timer = null;
        const facts = { online: telemetry.enabledNow(), automated: automated(), session: telemetry.stamps.sessionN(),
                        played: playedBefore(), calm: !modalOpen(), accountRounds: rounds };
        if (heardDue(facts)) openHeard();
      }, HEARD_DELAY_MS);
    };
    const watch = new MutationObserver(() => {
      if (heardAsked()) watch.disconnect();
      else if (timer === null || modalOpen()) arm();
    });
    watch.observe(document.body, { subtree: true, childList: true, attributes: true, attributeFilter: ["aria-modal"] });
    arm();
    return () => {
      watch.disconnect();
      if (timer !== null) clearTimeout(timer);
    };
  }, [calm, rounds]);
  return isOpen ? <HeardSheet /> : null;
}

/** Moves focus to the next (1) or previous (-1) button in `dialog`, wrapping. */
function stepFocus(dialog: HTMLElement | null, by: 1 | -1): void {
  const stops = Array.from(dialog?.querySelectorAll<HTMLElement>("button") ?? []);
  const at = stops.findIndex((b) => b === document.activeElement);
  const from = at < 0 && by < 0 ? 0 : at;
  stops[(from + by + stops.length) % stops.length]?.focus();
}

/** The one install-source ask (heardFrom.ts): the question, the five
 *  answers stacked as an iOS alert stacks its buttons, then Skip. One tap
 *  answers and closes; Skip, Escape and a tap on the scrim skip. It is drawn
 *  as the confirm sheet's centred card at every width. */
export default function HeardSheet() {
  const t = useT();
  const ref = useRef<HTMLDialogElement>(null);
  useModalHost(ref);
  const titleId = useId();
  const [pointerOpen, setPointerOpen] = useState(() => lastInputModality() === "pointer");
  const done = useRef(false);
  const answer = (source: HeardSource) => {
    if (done.current) return;
    done.current = true;
    telemetry.heard(source);
    closeHeard();
  };

  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    const previous = document.activeElement;
    if (typeof dialog.showModal === "function") dialog.showModal();
    else dialog.setAttribute("open", "");
    telemetry.heardShown();
    // Skip takes the first focus, so no answer starts out marked
    dialog.querySelector<HTMLButtonElement>(".heard-skip")?.focus({ focusVisible: lastInputModality() === "keyboard" });
    return () => {
      if (typeof dialog.close === "function") dialog.close();
      else dialog.removeAttribute("open");
      if (previous instanceof HTMLElement && previous.isConnected) previous.focus();
    };
  }, []);

  return (
    <dialog ref={ref} className="modal-backdrop leave-sheet-backdrop leave-sheet-card heard-sheet"
            role="dialog" aria-modal="true" aria-labelledby={titleId}
            data-pointer-open={pointerOpen ? "" : undefined}
            onCancel={(e) => { e.preventDefault(); answer("skip"); }}
            onClick={(e) => { if (e.target === e.currentTarget) answer("skip"); }}
            onKeyDown={(e) => {
              e.stopPropagation();
              if (pointerOpen) setPointerOpen(false);
              if (e.key === "Escape") { e.preventDefault(); answer("skip"); return; }
              if (e.key !== "Tab") return;
              e.preventDefault();
              stepFocus(ref.current, e.shiftKey ? -1 : 1);
            }}>
      <div className="leave-sheet heard">
        <h2 id={titleId} className="leave-sheet-title">{t("home.heardTitle")}</h2>
        <div className="heard-options">
          {heardOptions(isNative()).map((source) => (
            <button key={source} type="button" className="heard-option" data-source={source}
                    {...tapHandlers(() => answer(source))}>{t(LABEL[source])}</button>
          ))}
        </div>
        <button type="button" className="heard-skip" {...tapHandlers(() => answer("skip"))}>{t("home.heardSkip")}</button>
      </div>
    </dialog>
  );
}
