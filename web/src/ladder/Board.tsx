import { useEffect, useLayoutEffect, useState } from "react";
import { tx, useLocale, useT } from "../i18n";
import { BOT_GUIDE_PATH } from "../site/links";
import BotPage from "./BotPage";
import { NoBot, readLadder, type BoardData, type Profile } from "./data";
import Scores, { useLive } from "./Live";
import Replays from "./Replays";
import SiteFrame from "./SiteFrame";
import Standings from "./Standings";

/** How to enter a bot, linked to the guide that explains it. */
function Build() {
  const t = useT();
  const locale = useLocale();
  return <section className="build">
    <div>
      <h2>{t("watch.enter")}</h2>
      <p>{tx("watch.ladderHow", { guide: <a href={BOT_GUIDE_PATH[locale]}>{t("watch.ladderGuide")}</a> })}</p>
    </div>
    <a className="btn secondary" href="/ladder/start">{t("watch.build")}</a>
    <a className="report" href={locale === "en" ? "/report" : "/zh/report"}>{t("watch.report")}</a>
  </section>;
}

function BoardPage({ data }: { data: BoardData }) {
  const t = useT();
  const live = useLive(data.live);
  return <>
    <div className="intro">
      <h1 className="large-title ladder-title">{t("watch.ladder")} <span className="tag">{t("watch.beta")}</span></h1>
      <p className="lead">{t("watch.ladderAbout")}</p>
    </div>
    {live.length > 0 && <h2 className="sect">{t("watch.liveNow")}</h2>}
    <Scores games={live} />
    <Standings data={{ ...data, live }} />
    <Build />
    <Replays games={data.games} />
  </>;
}

const FIRST_RETRY_MS = 5000;
const LAST_RETRY_MS = 60000;

type State = BoardData | Profile | null | "loading" | "failed" | "missing";

/** The page's data. A failed read is asked for again, less often each time, so a busy minute heals by itself. */
function useLadder(botId: string | undefined): State {
  const [data, setData] = useState<State>("loading");
  useEffect(() => {
    const controller = new AbortController();
    let timer = 0;
    const read = (wait: number) => {
      readLadder(controller.signal, botId).then(result => {
        if (!controller.signal.aborted) setData(result);
      }).catch((error: unknown) => {
        if (controller.signal.aborted) return;
        setData(error instanceof NoBot ? "missing" : "failed");
        if (!(error instanceof NoBot)) timer = window.setTimeout(read, wait, Math.min(LAST_RETRY_MS, wait * 2));
      });
    };
    read(FIRST_RETRY_MS);
    return () => { controller.abort(); window.clearTimeout(timer); };
  }, [botId]);
  return data;
}

const NOTICE = { loading: "common.loading", failed: "watch.boardFailed", missing: "watch.noBot" } as const;

/** `onSettled` runs once the data is drawn, or its failure is. */
export default function Board({ botId, onSettled }: { botId?: string | undefined; onSettled?: (() => void) | undefined }) {
  const t = useT();
  const data = useLadder(botId);
  const settled = data !== "loading";
  useLayoutEffect(() => { if (settled) onSettled?.(); }, [settled, onSettled]);
  if (data === null) return null;
  if (typeof data === "string") return <SiteFrame><p className="ladder-note" role="status">{t(NOTICE[data])}</p></SiteFrame>;
  return <SiteFrame wide atTab={!("bot" in data)}>{"bot" in data ? <BotPage profile={data} /> : <BoardPage data={data} />}</SiteFrame>;
}
