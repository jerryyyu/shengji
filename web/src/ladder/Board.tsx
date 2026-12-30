import { useEffect, useLayoutEffect, useState } from "react";
import { useT, useLocale, type MessageKey } from "../i18n";
import { BOT_GUIDE_PATH } from "../site/links";
import { FOLLOW_MS } from "../watch/follow";

import { ladderDisabled } from "./disabled";
import SiteFrame from "./SiteFrame";
import Versus, { type Met } from "./Versus";

interface Standing {
  id: string;
  name: string;
  rank: number | null;
  provisional: boolean;
  pinned: boolean;
  rounds: number;
  partners: number;
  // null: a house bot no rating update has included yet
  rating: number | null;
  ci95: [number, number] | null;
}
interface Game {
  id: string;
  seats: { name: string; bot_id?: string }[];
  /** The team that won, seats 0 and 2 or seats 1 and 3; null when a forfeit ended the game. */
  winner_team?: number | null;
  rounds: number;
  ended_at: number;
  rated: boolean;
  rated_rounds?: number;
  house_fallbacks?: number;
  /** Two opponents came from one network, so the game never counts. */
  exhibition?: boolean;
}
/** A game being played: the round in play, and the levels it is played at. */
interface LiveGame {
  id: string;
  seats: { name: string }[];
  round: number;
  levels: [string, string];
  exhibition?: boolean;
}
interface Data {
  bots: Standing[];
  fit: { at: number } | null;
  games: Game[];
}

const HOUSE_NOTES: Record<string, MessageKey> = {
  h_r56: "watch.houseR56", h_standard: "watch.houseStandard",
  h_heuristic: "watch.houseHeuristic", h_random: "watch.houseRandom",
};

const houseNote = (id: string) => Object.prototype.hasOwnProperty.call(HOUSE_NOTES, id) ? HOUSE_NOTES[id] : undefined;

interface Profile {
  bot: { id: string; name: string };
  standing: Standing | null;
  games: Game[];
  playing_now?: boolean;
  /** The one game it plays now; null when it plays none, or several as a house bot. */
  live_game?: string | null;
  placement_target?: { rounds: number; partners: number };
  placement_needed?: { rounds: number; partners: number };
  rounds?: number;
  partners?: number;
  record?: { wins: number; losses: number };
  opponents?: Met[];
  partners_met?: Met[];
  history?: { at: number; rating: number; rounds: number; provisional: boolean }[];
}

async function readBoard(signal: AbortSignal, id?: string): Promise<Data | Profile | null> {
  if (id) {
    const response = await fetch(`/api/ladder/bots/${encodeURIComponent(id)}`, { signal });
    if (await ladderDisabled(response)) return null;
    if (!response.ok) throw new Error("profile unavailable");
    const result: Profile = await response.json();
    if (result.bot.id !== id) throw new Error("wrong profile");
    return result;
  }
  const [board, recent] = await Promise.all(["leaderboard", "games/recent"]
    .map(path => fetch("/api/ladder/" + path, { signal })));
  if (await ladderDisabled(board) || await ladderDisabled(recent)) return null;
  if (!board.ok || !recent.ok) throw new Error("ladder unavailable");
  const { bots, fit } = await board.json();
  const { games } = await recent.json();
  return { bots, fit, games };
}

/** A rank as the Leaderboard draws it: the top three on medal discs. */
function Rank({ bot }: { bot: Standing }) {
  if (bot.provisional || bot.rank === null) return <span className="lb-rank">—</span>;
  return bot.rank <= 3
    ? <span className={`lb-rank top medal-${bot.rank}`}>{bot.rank}</span>
    : <span className="lb-rank">{bot.rank}</span>;
}

function Rating({ bot }: { bot: Standing }) {
  return <>{bot.rating === null ? "—" : bot.rating.toFixed(0)}{!bot.pinned && bot.ci95 &&
    <span className="ci"> ± {((bot.ci95[1] - bot.ci95[0]) / 2).toFixed(0)}</span>}</>;
}

/** A house bot's one line, under its name where the table has the room. */
function HouseNote({ id }: { id: string }) {
  const t = useT();
  const note = houseNote(id);
  return note ? <small className="wide-only">{t(note)}</small> : null;
}

function Standings({ bots }: { bots: Standing[] }) {
  const t = useT();
  if (!bots.length) return <p className="ladder-note">{t("watch.noRatings")}</p>;
  return <table className="ladder-table standings">
    <thead><tr>
      <th scope="col">#</th><th scope="col">{t("watch.bot")}</th>
      <th scope="col">{t("watch.rating")}</th>
      <th scope="col" className="wide-only">{t("watch.partners")}</th>
      <th scope="col">{t("me.games.roundsHead")}</th>
    </tr></thead>
    <tbody>{bots.map(bot => <tr key={bot.id}>
      <td><Rank bot={bot} /></td>
      <th scope="row">
        <span className={houseNote(bot.id) ? "bot-name house" : "bot-name"}>
          <a href={`/ladder/bots/${bot.id}`}><bdi>{bot.name}</bdi></a>
          {bot.provisional && <span className="lb-new">{t("watch.newBot")}</span>}
        </span>
        <HouseNote id={bot.id} />
      </th>
      <td><Rating bot={bot} /></td>
      <td className="wide-only">{bot.partners}</td>
      <td>{bot.rounds}</td>
    </tr>)}</tbody>
  </table>;
}

/** The one side a bot sat on, or undefined. */
function sideOf(game: Game, botId: string | undefined) {
  const sides = new Set(game.seats.flatMap((seat, i) => botId && seat.bot_id === botId ? [i % 2] : []));
  return sides.size === 1 ? [...sides][0] : undefined;
}

/** A finished game's two teams, the winners in bold, and tagged unless the row says Won or Lost itself. */
function Teams({ game, tagged }: { game: Game; tagged: boolean }) {
  const t = useT();
  const pair = (team: number) => {
    const names = t("watch.partnership", { a: game.seats[team].name, b: game.seats[team + 2].name });
    if (game.winner_team !== team) return names;
    return <><b className="winner">{names}</b>{tagged && <> <span className="tag won">{t("me.games.won")}</span></>}</>;
  };
  return <>{pair(0)}{" "}{t("me.games.vs")}{" "}{pair(1)}</>;
}

/** Won or lost, on the profile of a bot that sat on one side of the game. */
function Outcome({ game, botId }: { game: Game; botId: string | undefined }) {
  const t = useT();
  const side = sideOf(game, botId);
  if (side === undefined || typeof game.winner_team !== "number") return null;
  const won = side === game.winner_team;
  return <span className={won ? "outcome won" : "outcome"}>{t(won ? "me.games.won" : "me.games.lost")}</span>;
}

/** The games being played, read again while the page shows; nothing when there are none or the read fails. */
function Live() {
  const t = useT();
  const [games, setGames] = useState<LiveGame[]>([]);
  useEffect(() => {
    const controller = new AbortController();
    const read = async () => {
      if (document.hidden) return;
      const response = await fetch("/api/ladder/games/live", { signal: controller.signal });
      if (!response.ok) return;
      const { games: now } = await response.json();
      if (!controller.signal.aborted && Array.isArray(now)) setGames(now);
    };
    const again = () => void read().catch(() => {});
    again();
    const timer = window.setInterval(again, FOLLOW_MS);
    return () => { controller.abort(); window.clearInterval(timer); };
  }, []);
  if (!games.length) return null;
  const pair = (game: LiveGame, team: number) =>
    t("watch.partnership", { a: game.seats[team].name, b: game.seats[team + 2].name });
  return <>
    <h2 className="grp-head">{t("watch.liveNow")}</h2>
    <ul className="grp live-games">{games.map(game => <li key={game.id}>
      <a className="grp-row two" href={`/ladder/games/${game.id}`}>
        <span className="grp-label">
          {pair(game, 0)}{" "}{t("me.games.vs")}{" "}{pair(game, 1)}
          <small>
            {t("watch.inPlay", { n: game.round })}{" · "}{t("me.games.levels", { a: game.levels[0], b: game.levels[1] })}
            {game.exhibition && <>{" · "}<span className="excluded">{t("watch.exhibition")}</span></>}
          </small>
        </span>
        <span className="grp-value chev"><span className="tag live">{t("watch.live")}</span></span>
      </a>
    </li>)}</ul>
  </>;
}

function Replays({ games, botId }: { games: Game[]; botId?: string }) {
  const t = useT();
  const locale = useLocale();
  return <>
    <h2 className="grp-head" id="recent">{t("watch.recent")}</h2>
    {games.length ? <ul className="grp">{games.map(game => <li key={game.id}>
      <a className="grp-row two" href={`/ladder/games/${game.id}`}>
        <span className="grp-label">
          <Teams game={game} tagged={sideOf(game, botId) === undefined} />
          <small>
            {new Date(game.ended_at * 1000).toLocaleString(locale, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })}
            {" · "}{game.rated_rounds === undefined
              ? t("me.games.rounds", { n: game.rounds })
              : t("watch.ratedRounds", { n: game.rated_rounds })}
            {!game.rated && <>{" · "}<span className="excluded">
              {t(game.exhibition ? "watch.exhibition" : game.house_fallbacks ? "watch.houseFallback" : "watch.excluded")}
            </span></>}
          </small>
        </span>
        <span className="grp-value chev"><Outcome game={game} botId={botId} /></span>
      </a>
    </li>)}</ul> : <p className="ladder-note">{t("me.games.noRounds")}</p>}
  </>;
}

function Placement({ profile }: { profile: Profile }) {
  const t = useT();
  const { standing, placement_needed: needed, placement_target: target, rounds, partners } = profile;
  if (!target || !needed || rounds === undefined || partners === undefined || (standing && !standing.provisional)) return null;
  if (!needed.rounds && !needed.partners) return <p className="ladder-note">{t("watch.awaitFit")}</p>;
  const roundProgress = Math.min(rounds, target.rounds);
  const partnerProgress = Math.min(partners, target.partners);
  return <div className="placement">
    <label>{t("watch.countedRounds")} <strong>{roundProgress} / {target.rounds}</strong>
      <progress value={roundProgress} max={target.rounds} />
    </label>
    <label>{t("watch.partners")} <strong>{partnerProgress} / {target.partners}</strong>
      <progress value={partnerProgress} max={target.partners} />
    </label>
  </div>;
}

/** Me's stat tiles: rank, rating (with its half-width while estimated) and rounds, then the share of rated games won. */
function Tiles({ standing, record }: { standing: Standing | null; record: Profile["record"] }) {
  const t = useT();
  const played = record ? record.wins + record.losses : 0;
  if (!standing && !played) return null;
  return <div className={played && standing ? "me-tiles summary four" : "me-tiles summary"}>
    {standing && <>
    <div className="me-tile"><b>{standing.provisional || standing.rank === null ? "—" : standing.rank}</b><span>{t("watch.rank")}</span></div>
    <div className="me-tile"><b>{standing.rating === null ? "—" : standing.rating.toFixed(0)}</b>
      <span>{t("watch.rating")}{!standing.pinned && standing.ci95 && ` ± ${((standing.ci95[1] - standing.ci95[0]) / 2).toFixed(0)}`}</span></div>
    <div className="me-tile"><b>{standing.rounds}</b><span>{t("me.games.roundsHead")}</span></div>
    </>}
    {record && played > 0 && <div className="me-tile"><b>{Math.round(100 * record.wins / played)}%</b>
      <span>{t("watch.winRate", { w: record.wins, l: record.losses })}</span></div>}
  </div>;
}

/** Daily ratings, newest first, in the rail beside the replays on a desktop. */
function History({ history }: { history: Profile["history"] }) {
  const t = useT();
  const locale = useLocale();
  if (!history?.length) return null;
  return <div className="rail">
    <h2 className="grp-head">{t("watch.daily")}</h2>
    <table className="ladder-table history">
      <thead><tr>
        <th scope="col">{t("watch.day")}</th>
        <th scope="col">{t("watch.rating")}</th>
        <th scope="col">{t("me.games.roundsHead")}</th>
      </tr></thead>
      <tbody>{history.slice().reverse().map(point => <tr key={point.at}>
        <th scope="row">{new Date(point.at * 1000).toLocaleDateString(locale, { timeZone: "UTC" })}</th>
        <td>{point.rating.toFixed(0)}{point.provisional && <span className="lb-new">{t("watch.newBot")}</span>}</td>
        <td>{point.rounds}</td>
      </tr>)}</tbody>
    </table>
  </div>;
}

function BotPage({ profile }: { profile: Profile }) {
  const t = useT();
  const { bot, standing, history } = profile;
  const note = houseNote(bot.id);
  const isNew = !standing || standing.provisional;
  useEffect(() => { document.title = `${bot.name} · ${t("watch.ladder")} · Sheng Ji`; }, [bot.name, t]);
  return <>
    <h1 className="large-title ladder-title"><bdi>{bot.name}</bdi>
      {isNew && <span className="lb-new">{t("watch.newBot")}</span>}
      {profile.playing_now && (profile.live_game
        ? <a className="tag live" href={`/ladder/games/${profile.live_game}`}>{t("watch.playingNow")}</a>
        : <span className="tag live">{t("watch.playingNow")}</span>)}
    </h1>
    {note && <p className="lead">{t(note)}</p>}
    <Tiles standing={standing} record={profile.record} />
    <Placement profile={profile} />
    <Versus opponents={profile.opponents ?? []} partners={profile.partners_met ?? []} />
    <div className={history?.length ? "ladder-cols" : undefined}>
    <div><Replays games={profile.games} botId={bot.id} /></div>
    <History history={history} />
    </div>
  </>;
}

/** What the ladder is and how a bot joins, linked to the guide that explains it. */
function Lead() {
  const t = useT();
  const locale = useLocale();
  const [before, after] = t("watch.ladderHow", { guide: "\n" }).split("\n");
  return <p className="lead">{t("watch.ladderAbout")}{locale === "en" && " "}{before}
    <a href={BOT_GUIDE_PATH[locale]}>{t("watch.ladderGuide")}</a>{after}</p>;
}

/** `onSettled` runs once the data is drawn, or its failure is. */
export default function Board({ botId, onSettled }: { botId?: string | undefined; onSettled?: (() => void) | undefined }) {
  const t = useT();
  const locale = useLocale();
  const [data, setData] = useState<Data | Profile | null | "loading" | "failed">("loading");
  useEffect(() => {
    const controller = new AbortController();
    void readBoard(controller.signal, botId).then(result => {
      if (!controller.signal.aborted) setData(result);
    }).catch(() => {
      if (!controller.signal.aborted) setData("failed");
    });
    return () => controller.abort();
  }, [botId]);
  const settled = data !== "loading";
  useLayoutEffect(() => { if (settled) onSettled?.(); }, [settled, onSettled]);
  if (data === null) return null;
  if (typeof data === "string") return <SiteFrame>
    <p className="ladder-note" role="status">{t(data === "loading" ? "common.loading" : "watch.boardFailed")}</p>
  </SiteFrame>;
  if ("bot" in data) return <SiteFrame wide><BotPage profile={data} /></SiteFrame>;
  return <SiteFrame atTab wide>
    <div className="ladder-head">
      <div>
        <h1 className="large-title ladder-title">{t("watch.ladder")} <span className="tag">{t("watch.beta")}</span></h1>
        <Lead />
      </div>
      <a className="btn secondary wide" href="/ladder/start">{t("watch.build")}</a>
    </div>
    <div className="ladder-cols">
      <div>
        <Standings bots={data.bots} />
        {data.fit && <p className="ladder-note">{t("watch.rankedBy")} {t("watch.updated", { at: new Date(data.fit.at * 1000).toLocaleString(locale) })}</p>}
        <p className="ladder-note"><a href={locale === "en" ? "/report" : "/zh/report"}>{t("watch.report")}</a></p>
      </div>
      <div className="rail"><Live /><Replays games={data.games} /></div>
    </div>
  </SiteFrame>;
}
