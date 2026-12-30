import { useState } from "react";
import { useLocale, useT } from "../i18n";
import { sideOf, type Game } from "./data";
import Pair from "./Pair";

const FIRST = 10;

/** When it ended, how long it was, and why it does not count when it does not. */
function Facts({ game }: { game: Game }) {
  const t = useT();
  const locale = useLocale();
  const ended = new Date(game.ended_at * 1000)
    .toLocaleString(locale, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
  const fallback = game.house_fallbacks ? "watch.houseFallback" : "watch.excluded";
  return <small>{ended}{" · "}{game.rated_rounds === undefined
    ? t("me.games.rounds", { n: game.rounds })
    : t("watch.ratedRounds", { n: game.rated_rounds })}
    {!game.rated && <>{" · "}<span className="excluded">{t(game.exhibition ? "watch.exhibition" : fallback)}</span></>}
  </small>;
}

/** A game as a sentence, winners first. */
function Beat({ game }: { game: Game }) {
  const t = useT();
  const decided = typeof game.winner_team === "number";
  const first = game.winner_team === 1 ? 1 : 0;
  const winners = <Pair seats={game.seats} team={first} />;
  return <a className="rp" href={`/ladder/games/${game.id}`}>
    <span className="txt">{decided ? <b>{winners}</b> : winners}
      {" "}<span className="dim">{t(decided ? "watch.beat" : "me.games.vs")}</span>{" "}
      <Pair seats={game.seats} team={1 - first} /></span>
    <Facts game={game} />
  </a>;
}

/** The same game from the seat of the bot whose page this is. */
function Mine({ game, botId, side }: { game: Game; botId: string; side: number }) {
  const t = useT();
  const seat = game.seats.findIndex(s => s.bot_id === botId);
  const won = game.winner_team === side;
  const result = won ? "me.games.won" : "me.games.lost";
  return <a className="rp mine" href={`/ladder/games/${game.id}`}>
    <span className={won ? "res won" : "res"}>{typeof game.winner_team === "number" ? t(result) : "—"}</span>
    <span className="txt"><span className="dim">{t("watch.with")}</span>{" "}
      <bdi className="nm">{game.seats[(seat + 2) % 4].name}</bdi>{" "}
      <span className="dim">{t("watch.against")}</span>{" "}
      <Pair seats={game.seats} team={1 - side} /></span>
    <Facts game={game} />
  </a>;
}

export default function Replays({ games, botId }: { games: Game[]; botId?: string }) {
  const t = useT();
  const [all, setAll] = useState(false);
  const row = (game: Game) => {
    const side = sideOf(game, botId);
    return botId && side !== undefined ? <Mine game={game} botId={botId} side={side} /> : <Beat game={game} />;
  };
  return <>
    <h2 className="sect" id="recent">{t("watch.recent")}</h2>
    {!games.length && <p className="ladder-note">{t("watch.noGames")}</p>}
    {games.length > 0 && <ul className="grp">{(all ? games : games.slice(0, FIRST)).map(game =>
      <li key={game.id}>{row(game)}</li>)}</ul>}
    {games.length > FIRST && !all && <button type="button" className="more" onClick={() => setAll(true)}>{t("watch.showMore")}</button>}
  </>;
}
