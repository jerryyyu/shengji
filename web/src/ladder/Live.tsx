import { useEffect, useState } from "react";
import { useT } from "../i18n";
import { FOLLOW_MS } from "../watch/follow";
import { readLive, type LiveGame } from "./data";
import Pair from "./Pair";

/** The games being played, read again while the page shows. A failed read keeps the last answer. */
export function useLive(first: LiveGame[]): LiveGame[] {
  const [games, setGames] = useState(first);
  useEffect(() => {
    const controller = new AbortController();
    const read = () => {
      if (document.hidden) return;
      readLive(controller.signal).then(now => {
        if (!controller.signal.aborted) setGames(now);
      }).catch(() => {});
    };
    const timer = window.setInterval(read, FOLLOW_MS);
    return () => { controller.abort(); window.clearInterval(timer); };
  }, []);
  return games;
}

export const LEVELS = ["2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K", "A"];

function Score({ game }: { game: LiveGame }) {
  const t = useT();
  const levels = game.levels.map(level => LEVELS.indexOf(level));
  return <a className="score" href={`/ladder/games/${game.id}`}>
    <span className="score-top">
      <span className="playing"><i className="live-dot" />{t("watch.watchLive")}</span>
      {t("watch.roundNumber", { n: game.round })}
      <span className="lv">{t("watch.level")}</span>
    </span>
    {[0, 1].map(team => <span key={team} className={levels[team] >= levels[1 - team] ? "score-team ahead" : "score-team"}>
      <span className="side"><Pair seats={game.seats} team={team} /></span><b>{game.levels[team]}</b>
    </span>)}
    {game.exhibition && <small className="excluded">{t("watch.exhibition")}</small>}
  </a>;
}

/** Each live game as a scoreboard. A phone starts with two of them. */
export default function Scores({ games }: { games: LiveGame[] }) {
  const t = useT();
  const [all, setAll] = useState(false);
  if (!games.length) return null;
  const shape = new Map([[1, " one"], [4, " four"]]).get(games.length) ?? "";
  return <>
    <ul className={`scores${shape}${all ? " all" : ""}`}>{games.map(game => <li key={game.id}><Score game={game} /></li>)}</ul>
    {games.length > 2 && !all && <button type="button" className="more live-more" onClick={() => setAll(true)}>
      {t("watch.showAllGames", { n: games.length })}</button>}
  </>;
}
