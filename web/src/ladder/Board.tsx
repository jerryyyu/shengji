import { useEffect, useState } from "react";
import { useT, useLocale } from "../i18n";

interface Standing {
  id: string;
  name: string;
  rank: number | null;
  provisional: boolean;
  pinned: boolean;
  rounds: number;
  rating: number;
  ci95: [number, number];
}
interface Game {
  id: string;
  seats: { name: string }[];
  rounds: number;
  ended_at: number;
  rated: boolean;
}
interface Data {
  bots: Standing[];
  fit: { at: number } | null;
  games: Game[];
}

async function readBoard(signal: AbortSignal): Promise<Data | null> {
  const [board, recent] = await Promise.all(["leaderboard", "games/recent?current_engine=true"]
    .map(path => fetch("/api/ladder/" + path, { signal })));
  if (board.status === 503 || recent.status === 503) return null;
  if (!board.ok || !recent.ok) throw new Error("ladder unavailable");
  const { bots, fit } = await board.json();
  const { games } = await recent.json();
  return { bots, fit, games };
}

function Standings({ bots }: { bots: Standing[] }) {
  const t = useT();
  if (!bots.length) return <p>{t("watch.noRatings")}</p>;
  return <table>
    <caption>{t("watch.interval")}</caption>
    <thead><tr>
      <th scope="col">#</th><th scope="col">{t("watch.bot")}</th>
      <th scope="col">{t("watch.rating")}</th><th scope="col">{t("me.games.roundsHead")}</th>
    </tr></thead>
    <tbody>{bots.map(bot => <tr key={bot.id}>
      <td>{bot.provisional ? "—" : bot.rank}</td>
      <th scope="row"><bdi>{bot.name}</bdi>{bot.provisional && <small>{t("watch.newBot")}</small>}</th>
      <td>{bot.rating.toFixed(1)}{!bot.pinned &&
        <span> ± {((bot.ci95[1] - bot.ci95[0]) / 2).toFixed(1)}</span>}</td>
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
          {" · "}{t("me.games.rounds", { n: game.rounds })}
          {!game.rated && <small>{t("watch.excluded")}</small>}
        </div>
      </div>
      <svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true">
        <path fill="currentColor" d="M4 2 L15 8 L4 14 Z" />
      </svg>
    </a>
  </li>)}</ul>;
}

export default function Board() {
  const t = useT();
  const locale = useLocale();
  const [data, setData] = useState<Data | null | "loading" | "failed">("loading");
  useEffect(() => {
    const controller = new AbortController();
    void readBoard(controller.signal).then(result => {
      if (!controller.signal.aborted) setData(result);
    }).catch(() => {
      if (!controller.signal.aborted) setData("failed");
    });
    return () => controller.abort();
  }, []);
  if (data === null) return null;
  if (typeof data === "string") return <p role="status">{t(data === "loading" ? "common.loading" : "watch.boardFailed")}</p>;
  return <>
    <h1>{t("watch.ladder")} <small>{t("watch.beta")}</small></h1>
    {data.fit && <p>{t("watch.updated", { at: new Date(data.fit.at * 1000).toLocaleString(locale) })}</p>}
    <Standings bots={data.bots} />
    <h2>{t("watch.recent")}</h2>
    <Replays games={data.games} />
  </>;
}
