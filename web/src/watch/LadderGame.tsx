import { ladderDisabled } from "../ladder/disabled";
import { useEffect, useState } from "react";
import { SUIT_SYMBOL } from "../components/Card";
import { useT } from "../i18n";
import SiteFrame from "../ladder/SiteFrame";
import { usePhoneLayout } from "../phoneLayout";
import { syncCanonical } from "../siteOrigin";
import WatchScreen, { load, type Loaded } from "./WatchScreen";
import type { WatchDoc } from "./api";
import GameSummary, { type Summary } from "./GameSummary";
import { FOLLOW_MS } from "./follow";
import "../site/site.css";
import "../ladder/ladder.css";
import "./ladder.css";

interface Listing {
  /** The game is still being played. */
  live?: boolean;
  players: string[];
  /** Null when a forfeit ended the game. */
  winner_team?: number | null;
  forfeited?: string[];
  /** Null while the game is played, and where its log cannot be summed up. */
  summary?: Summary | null;
  /** The level each team is on after the rounds listed. */
  levels: [string, string];
  rounds: { round: number; winner_team: number; level_change: number; banker: number; trump: string; trump_rank: string }[];
}

/** `next` is the round in play that the page waits to open. "failed" may pass, so a followed game keeps
 *  its page and reads again; "missing" is the server's own answer and ends the wait. */
type Page = { list: Listing; next?: number } | { replay: Loaded } | "loading" | "failed" | "missing" | "disabled";

const ask = (game: string, round: number, signal: AbortSignal) =>
  fetch(`/api/ladder/games/${game}/rounds${round ? `/${round}` : ""}`, { signal });

/** The page for a round with no replay: the wait for the one in play, or the game's list once no round followed.
 *  A round the list already has finished between the two reads, so its replay is asked for once more. */
async function between(game: string, round: number, signal: AbortSignal): Promise<Page> {
  const response = await ask(game, 0, signal);
  if (!response.ok) return "failed";
  const list: Listing = await response.json();
  if (round <= list.rounds.length) return opened(await ask(game, round, signal), game, round);
  if (round !== list.rounds.length + 1) return "failed";
  return list.live ? { list, next: round } : { list };
}

const isLive = (page: Page) => typeof page !== "string" && "list" in page && !!page.list.live;

async function read(game: string, round: number, signal: AbortSignal): Promise<Page> {
  const response = await ask(game, round, signal);
  if (await ladderDisabled(response)) return "disabled";
  return round && response.status === 404 ? between(game, round, signal) : opened(response, game, round);
}

async function opened(response: Response, game: string, round: number): Promise<Page> {
  if (!response.ok) return response.status === 404 ? "missing" : "failed";
  if (!round) return { list: await response.json() };
  const doc: WatchDoc = await response.json();
  if (doc.table !== game || doc.round !== round || !doc.finished || !doc.rerun) return "failed";
  const replay = load(doc);
  return replay ? { replay } : "failed";
}

/** Who gave the game up: it ended there, with no winner. */
function Forfeits({ names }: { names: string[] }) {
  const t = useT();
  return names.map(name => <p key={name} className="ladder-note">{t("watch.forfeited", { name })}</p>);
}

/** Both teams, each with its level and the rounds it won, the game's winner marked. */
function Score({ list }: { list: Listing }) {
  const t = useT();
  const team = (n: number) => <span className={list.winner_team === n ? "winner" : undefined}>
    {t("watch.partnership", { a: list.players[n], b: list.players[n + 2] })}
    {list.winner_team === n && <> <span className="tag won">{t("me.games.won")}</span></>}
    <small>{t("watch.onLevel", { level: list.levels[n] })}{" · "}{t("watch.roundsWon", { n: list.rounds.filter(r => r.winner_team === n).length })}</small>
  </span>;
  return <h1>{team(0)}<small>{t("me.games.vs")}</small>{team(1)}</h1>;
}

function Kind({ live }: { live: boolean }) {
  const t = useT();
  return live ? <span className="tag live">{t("watch.live")}</span> : <>{t("watch.replay")}</>;
}

/** What a game being played adds: the round in play, and the way to follow it from its latest finished round. */
function InPlay({ list, base, waiting }: { list: Listing; base: string; waiting: boolean }) {
  const t = useT();
  const done = list.rounds.length;
  if (!list.live) return null;
  return <div className="in-play">
    <p className="ladder-note"><strong role="status">{t("watch.inPlay", { n: done + 1 })}</strong> {t("watch.behind")}</p>
    {!waiting && <a className="btn secondary wide" href={`${base}/${Math.max(1, done)}`}>{t("watch.watchLive")}</a>}
  </div>;
}

/** A round's result under one team's heading: won, with the levels gained, or lost. */
function Result({ list, team, winner, gain }: { list: Listing; team: number; winner: number; gain: number }) {
  const t = useT();
  const won = winner === team;
  return <span className={won ? "result won" : "result"}>
    <span className="sr-only">{t("watch.partnership", { a: list.players[team], b: list.players[team + 2] })} </span>
    {t(won ? "me.games.won" : "me.games.lost")}{won && gain > 0 && ` +${gain}`}
  </span>;
}

/** The tab's title and canonical link: a round by its number, the list by its teams. */
function usePageName(base: string, round: number, page: Page) {
  const t = useT();
  const live = isLive(page);
  const players = typeof page !== "string" && "list" in page ? page.list.players : undefined;
  useEffect(() => {
    const pair = (a: number) => players ? t("watch.partnership", { a: players[a], b: players[a + 2] }) : "";
    const teams = players && `${pair(0)} ${t("me.games.vs")} ${pair(1)}`;
    const name = round ? t("me.games.round", { n: round }) : teams;
    document.title = [name, t(live ? "watch.live" : "watch.replay"), "Sheng Ji"].filter(Boolean).join(" · ");
    syncCanonical(round ? `${base}/${round}` : base);
  }, [base, round, players, live, t]);
}

/** The trick a shared link names, for the round it opened. */
function useSharedTrick(opened: boolean): number {
  const [trick] = useState(() => Number(/^#t([1-9]\d?)$/.exec(location.hash)?.[1] ?? 0));
  return opened ? trick : 0;
}

export default function LadderGame({ game, initial }: { game: string; initial: number }) {
  const t = useT();
  const [round, setRound] = useState(initial);
  const [page, setPage] = useState<Page>("loading");
  const [reads, setReads] = useState(0);
  const trick = useSharedTrick(round === initial);
  const { rotated } = usePhoneLayout(typeof page !== "string" && "replay" in page);
  const base = `/ladder/games/${game}`;
  useEffect(() => {
    const controller = new AbortController();
    void read(game, round, controller.signal).catch((): Page => "failed").then((result) => {
      if (controller.signal.aborted) return;
      if (round && typeof result !== "string" && "list" in result && !result.next) {
        history.replaceState(null, "", base);
        setRound(0);
      }
      // a read that fails while the game is followed leaves the page as it is
      setPage(shown => result === "failed" && isLive(shown) ? shown : result);
    });
    return () => controller.abort();
  }, [game, base, round, reads]);
  const live = isLive(page);
  useEffect(() => {
    if (!live) return;
    const timer = window.setTimeout(() => setReads(n => n + 1), FOLLOW_MS);
    return () => window.clearTimeout(timer);
  }, [live, round, reads]);

  usePageName(base, round, page);

  const leave = () => location.replace(base);
  const advance = () => {
    history.replaceState(null, "", `${base}/${round + 1}`);
    setPage("loading");
    setRound(round + 1);
  };
  if (page === "disabled") return null;
  if (typeof page !== "string" && "replay" in page) {
    return <div className={rotated ? "app rotated" : "app"}>
      <WatchScreen mode="ranked" ladder={{ round: page.replay, trick, leave, advance }} />
    </div>;
  }
  return <div className="site ladder-game">
    <SiteFrame>
    <p className="ladder-game-label"><Kind live={live} /></p>
    {typeof page === "string" ? <>
      <p role="status">{t(page === "loading" ? "common.loading" : "watch.failed")}</p>
      {round > 0 && <a href={base}>{t("me.games.roundsHead")}</a>}
    </> : <>
      <Score list={page.list} />
      <Forfeits names={page.list.forfeited ?? []} />
      <InPlay list={page.list} base={base} waiting={!!page.next} />
      {page.list.summary && <GameSummary summary={page.list.summary} players={page.list.players} base={base} />}
      <div className="ladder-game-heads" aria-hidden="true">
        <span />
        {[0, 1].map(n => <span key={n}><bdi>{page.list.players[n]}</bdi><bdi>{page.list.players[n + 2]}</bdi></span>)}
        <span />
      </div>
      <ol reversed>{page.list.rounds.slice().reverse().map(({ round: n, winner_team: team, level_change: gain, banker, trump, trump_rank }) =>
        <li key={n}><a href={`${base}/${n}`}>
          <span><strong>{t("me.games.round", { n })}</strong>
            <small>{t("me.replay.trump")} {trump === "NT" ? t("table.nt") : SUIT_SYMBOL[trump] ?? trump} {trump_rank}
              {" · "}{t("me.replay.banker")} <bdi>{page.list.players[banker]}</bdi></small>
          </span>
          {[0, 1].map(n => <Result key={n} list={page.list} team={n} winner={team} gain={gain} />)}
          <svg aria-hidden="true" viewBox="0 0 16 16" width="16" height="16">
            <path fill="currentColor" d="M4 2 L15 8 L4 14 Z" />
          </svg>
        </a></li>)}</ol>
    </>}
    </SiteFrame>
  </div>;
}
