import { ladderDisabled } from "../ladder/disabled";
import { useEffect, useState } from "react";
import { SUIT_SYMBOL } from "../components/Card";
import { useT } from "../i18n";
import SiteFrame from "../ladder/SiteFrame";
import { usePhoneLayout } from "../phoneLayout";
import { syncCanonical } from "../siteOrigin";
import WatchScreen, { load, type Loaded } from "./WatchScreen";
import type { WatchDoc } from "./api";
import "../site/site.css";
import "../ladder/ladder.css";
import "./ladder.css";

interface Listing {
  players: string[];
  /** Null when a forfeit ended the game. */
  winner_team?: number | null;
  forfeited?: string[];
  rounds: { round: number; winner_team: number; level_change: number; banker: number; trump: string; trump_rank: string }[];
}

type Page = { list: Listing } | { replay: Loaded } | "loading" | "failed" | "disabled";

async function read(game: string, round: number, signal: AbortSignal): Promise<Page> {
  const response = await fetch(`/api/ladder/games/${game}/rounds${round ? `/${round}` : ""}`, { signal });
  if (await ladderDisabled(response)) return "disabled";
  if (!response.ok) return "failed";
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

/** Both teams with the rounds each won, the game's winner marked. */
function Score({ list }: { list: Listing }) {
  const t = useT();
  const team = (n: number) => <span className={list.winner_team === n ? "winner" : undefined}>
    {t("watch.partnership", { a: list.players[n], b: list.players[n + 2] })}
    {list.winner_team === n && <> <span className="tag won">{t("me.games.won")}</span></>}
    <small>{t("watch.roundsWon", { n: list.rounds.filter(r => r.winner_team === n).length })}</small>
  </span>;
  return <h1>{team(0)}<small>{t("me.games.vs")}</small>{team(1)}</h1>;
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
  const players = typeof page !== "string" && "list" in page ? page.list.players : undefined;
  useEffect(() => {
    const pair = (a: number) => players ? t("watch.partnership", { a: players[a], b: players[a + 2] }) : "";
    const teams = players && `${pair(0)} ${t("me.games.vs")} ${pair(1)}`;
    const name = round ? t("me.games.round", { n: round }) : teams;
    document.title = [name, t("watch.replay"), "Sheng Ji"].filter(Boolean).join(" · ");
    syncCanonical(round ? `${base}/${round}` : base);
  }, [base, round, players, t]);
}

export default function LadderGame({ game, initial }: { game: string; initial: number }) {
  const t = useT();
  const [round, setRound] = useState(initial);
  const [page, setPage] = useState<Page>("loading");
  const { rotated } = usePhoneLayout(typeof page !== "string" && "replay" in page);
  const base = `/ladder/games/${game}`;
  useEffect(() => {
    const controller = new AbortController();
    void read(game, round, controller.signal).catch((): Page => "failed").then((result) => {
      if (!controller.signal.aborted) setPage(result);
    });
    return () => controller.abort();
  }, [game, round]);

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
      <WatchScreen mode="ranked" ladder={{ round: page.replay, leave, advance }} />
    </div>;
  }
  return <div className="site ladder-game">
    <SiteFrame>
    <p className="ladder-game-label">{t("watch.replay")}</p>
    {typeof page === "string" ? <>
      <p role="status">{t(page === "loading" ? "common.loading" : "watch.failed")}</p>
      {round > 0 && <a href={base}>{t("me.games.roundsHead")}</a>}
    </> : <>
      <Score list={page.list} />
      <Forfeits names={page.list.forfeited ?? []} />
      <div className="ladder-game-heads" aria-hidden="true">
        <span />
        {[0, 1].map(n => <span key={n}><bdi>{page.list.players[n]}</bdi><bdi>{page.list.players[n + 2]}</bdi></span>)}
        <span />
      </div>
      <ol>{page.list.rounds.map(({ round: n, winner_team: team, level_change: gain, banker, trump, trump_rank }) =>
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
