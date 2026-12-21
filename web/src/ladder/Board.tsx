import { useEffect, useState } from "react";
import { useT, useLocale, type MessageKey } from "../i18n";

import SiteFrame from "./SiteFrame";

interface Standing {
  id: string;
  name: string;
  rank: number | null;
  provisional: boolean;
  pinned: boolean;
  rounds: number;
  // null: a house bot no rating update has included yet
  rating: number | null;
  ci95: [number, number] | null;
}
interface Game {
  id: string;
  seats: { name: string }[];
  rounds: number;
  ended_at: number;
  rated: boolean;
  rated_rounds?: number;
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

interface Profile {
  bot: { id: string; name: string };
  standing: Standing | null;
  games: Game[];
  playing_now?: boolean;
  placement_target?: { rounds: number; partners: number };
  placement_needed?: { rounds: number; partners: number };
  rounds?: number;
  partners?: number;
  history?: { at: number; rating: number; rounds: number; provisional: boolean }[];
}

async function readBoard(signal: AbortSignal, id?: string): Promise<Data | Profile | null> {
  if (id) {
    const response = await fetch(`/api/ladder/bots/${encodeURIComponent(id)}?current_engine=true`, { signal });
    if (response.status === 503) return null;
    if (!response.ok) throw new Error("profile unavailable");
    const result: Profile = await response.json();
    if (result.bot.id !== id) throw new Error("wrong profile");
    return result;
  }
  const [board, recent] = await Promise.all(["leaderboard", "games/recent?current_engine=true"]
    .map(path => fetch("/api/ladder/" + path, { signal })));
  if (board.status === 503 || recent.status === 503) return null;
  if (!board.ok || !recent.ok) throw new Error("ladder unavailable");
  const { bots, fit } = await board.json();
  const { games } = await recent.json();
  return { bots, fit, games };
}

function Standings({ bots, profile = false }: { bots: Standing[]; profile?: boolean }) {
  const t = useT();
  if (!bots.length) return <p>{t("watch.noRatings")}</p>;
  return <table className={profile ? "summary" : "standings"}>
    <thead><tr>
      <th scope="col">#</th>{!profile && <th scope="col">{t("watch.bot")}</th>}
      <th scope="col">{t("watch.rating")}</th><th scope="col">{t("me.games.roundsHead")}</th>
    </tr></thead>
    <tbody>{bots.map(bot => <tr key={bot.id}>
      <td>{bot.provisional ? "—" : bot.rank}</td>
      {!profile && <th scope="row">
        <a href={`/ladder/bots/${bot.id}`}><bdi>{bot.name}</bdi></a>
        {bot.provisional && <small className="new-bot">{t("watch.newBot")}</small>}
      </th>}
      <td>{bot.rating === null ? "—" : bot.rating.toFixed(0)}{!bot.pinned && bot.ci95 &&
        <span> ± {((bot.ci95[1] - bot.ci95[0]) / 2).toFixed(0)}</span>}</td>
      <td>{bot.rounds}</td>
    </tr>)}</tbody>
  </table>;
}

function Replays({ games }: { games: Game[] }) {
  const t = useT();
  const locale = useLocale();
  if (!games.length) return <p>{t("me.games.noRounds")}</p>;
  return <ul>{games.map(game => <li key={game.id}>
    <a href={`/ladder/games/${game.id}`}>
      <div>
        <strong>{t("watch.partnership", { a: game.seats[0].name, b: game.seats[2].name })}</strong>
        {" "}{t("me.games.vs")}{" "}
        <strong>{t("watch.partnership", { a: game.seats[1].name, b: game.seats[3].name })}</strong>
        <div className="detail">
          {new Date(game.ended_at * 1000).toLocaleString(locale, { dateStyle: "medium", timeStyle: "short" })}
          {" · "}{game.rated_rounds === undefined
            ? t("me.games.rounds", { n: game.rounds })
            : t("watch.ratedRounds", { n: game.rated_rounds })}
          {!game.rated && <small>{t("watch.excluded")}</small>}
        </div>
      </div>
      <svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true">
        <path fill="currentColor" d="M4 2 L15 8 L4 14 Z" />
      </svg>
    </a>
  </li>)}</ul>;
}

function Placement({ profile }: { profile: Profile }) {
  const t = useT();
  const { standing, placement_needed: needed, placement_target: target, rounds, partners } = profile;
  if (!target || !needed || rounds === undefined || partners === undefined || (standing && !standing.provisional)) return null;
  if (!needed.rounds && !needed.partners) return <p>{t("watch.awaitFit")}</p>;
  const roundProgress = Math.min(rounds, target.rounds);
  const partnerProgress = Math.min(partners, target.partners);
  return <div className="placement">
    <label>{t("me.games.roundsHead")} <strong>{roundProgress} / {target.rounds}</strong>
      <progress value={roundProgress} max={target.rounds} />
    </label>
    <label>{t("watch.partners")} <strong>{partnerProgress} / {target.partners}</strong>
      <progress value={partnerProgress} max={target.partners} />
    </label>
  </div>;
}

function BotPage({ profile }: { profile: Profile }) {
  const t = useT();
  const locale = useLocale();
  const { bot, standing, history } = profile;
  const note = Object.hasOwn(HOUSE_NOTES, bot.id) ? HOUSE_NOTES[bot.id] : undefined;
  return <>
    <h1><bdi>{bot.name}</bdi> <small>{t("watch.beta")}</small></h1>
    {note && <p>{t(note)}</p>}
    <div className="status">
      {(!standing || standing.provisional) && <small className="new-bot">{t("watch.newBot")}</small>}
      {profile.playing_now && <small>{t("watch.playingNow")}</small>}
    </div>
    {standing && <Standings bots={[{ ...standing, rounds: profile.rounds ?? standing.rounds }]} profile />}
    <Placement profile={profile} />
    <h2>{t("watch.recent")}</h2>
    <Replays games={profile.games} />
    {history && history.length > 0 && <>
      <h2>{t("watch.daily")}</h2>
      <table>
        <thead><tr>
          <th scope="col">{t("watch.day")}</th>
          <th scope="col">{t("watch.rating")}</th>
          <th scope="col">{t("me.games.roundsHead")}</th>
        </tr></thead>
        <tbody>{history.slice().reverse().map(point => <tr key={point.at}>
          <th scope="row">{new Date(point.at * 1000).toLocaleDateString(locale, { timeZone: "UTC" })}</th>
          <td>{point.rating.toFixed(0)}{point.provisional && <small className="new-bot">{t("watch.newBot")}</small>}</td>
          <td>{point.rounds}</td>
        </tr>)}</tbody>
      </table>
    </>}
  </>;
}

export default function Board({ botId }: { botId?: string }) {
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
  if (data === null) return null;
  if (typeof data === "string") return <>
    <p role="status">{t(data === "loading" ? "common.loading" : "watch.boardFailed")}</p>
    {botId && data === "failed" && <a href="/ladder">{t("watch.ladder")}</a>}
  </>;
  if ("bot" in data) return <SiteFrame back><BotPage profile={data} /></SiteFrame>;
  return <SiteFrame>
    <h1>{t("watch.ladder")} <small>{t("watch.beta")}</small></h1>
    <p className="lead">{t("watch.ladderAbout")}</p>
    <a className="action wide" href="/ladder/start">{t("watch.joinCta")} ›</a>
    <a className="more" href="#recent">{t("watch.recent")} ›</a>
    {data.fit && <p>{t("watch.updated", { at: new Date(data.fit.at * 1000).toLocaleString(locale) })}</p>}
    <Standings bots={data.bots} />
    <h2 id="recent">{t("watch.recent")}</h2>
    <Replays games={data.games} />
  </SiteFrame>;
}
