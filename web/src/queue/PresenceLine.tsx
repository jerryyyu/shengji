import { useT } from "../i18n";
import { watch } from "../watch/store";
import type { QueueView } from "./store";
import { labelList } from "./tableText";
import { watchLine } from "./watchLine";

/** The one line under Play and Duo, a button that opens watching: how many
 *  play in the chosen mode, or "Watch a replay". Until the socket opens it is
 *  Play's connection status: "Connecting…", then, with `offline` (the offline
 *  controls), a grey "Offline". It keeps its height with nothing to say, so
 *  the page under it never moves. */
export default function PresenceLine({ q, online, offline = false }: {
  q: QueueView | null; online: boolean; offline?: boolean;
}) {
  const t = useT();
  if (offline || !online || !q) {
    return (
      <p className={`play-presence ${offline ? "offline" : "connecting"}`} role="status">
        <span className="play-presence-dot" aria-hidden="true" />
        <span>{offline ? t("home.offline") : t("home.connecting")}</span>
      </p>
    );
  }
  const line = watchLine(q.presence, q.playMode);
  return (
    <p className="play-presence">
      {line ? (
        <button type="button" className="play-presence-watch" onClick={() => watch.open(line.mode)}
                aria-label={line.live ? labelList([line.text, t("watch.liveLink")]) : undefined}>
          {line.live ? <span className="play-presence-dot" aria-hidden="true" /> : null}
          <span>{line.text}<span className="play-presence-chev" aria-hidden="true">›</span></span>
        </button>
      ) : null}
    </p>
  );
}
