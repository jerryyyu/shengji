import { useT } from "../i18n";
import { tapHandlers } from "../tap";
import { ICON } from "./icons";
import type { Speed } from "./playback";

export function Icon({ d }: { d: string }) {
  return <svg viewBox="0 0 24 24" aria-hidden="true"><path d={d} /></svg>;
}

export interface TransportProps {
  atStart: boolean;
  atEnd: boolean;
  paused: boolean;
  speed: Speed;
  back: () => void;
  forward: () => void;
  toggle: () => void;
  faster: () => void;
}

/** Previous trick, pause, next trick and the speed. The table changes under
 *  these on every play, so they answer the touch itself (tap.ts). */
export function Transport({ atStart, atEnd, paused, speed, back, forward, toggle, faster }: TransportProps) {
  const t = useT();
  return <>
    <button type="button" className="watch-ctl" aria-label={t("watch.back")}
            disabled={atStart} {...tapHandlers(back)}><Icon d={ICON.back} /></button>
    <button type="button" className="watch-ctl" aria-label={paused ? t("watch.resume") : t("watch.pause")}
            aria-pressed={paused} {...tapHandlers(toggle)}><Icon d={paused ? ICON.play : ICON.pause} /></button>
    <button type="button" className="watch-ctl" aria-label={t("watch.forward")}
            disabled={atEnd} {...tapHandlers(forward)}><Icon d={ICON.forward} /></button>
    <button type="button" className="watch-ctl watch-speed" aria-label={t("watch.speed", { n: speed })}
            {...tapHandlers(faster)}>{speed}×</button>
  </>;
}
