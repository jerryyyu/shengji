import { useT } from "../i18n";

/** The round that gained the most levels, the trick worth the most points, and the round nearest 80. */
type Moment =
  | { kind: "gain"; round: number; team: number; levels: number }
  | { kind: "trick"; round: number; trick: number; seat: number; points: number }
  | { kind: "close"; round: number; team: number; points: number };
export interface Summary {
  /** What each seat's own winning tricks took. */
  seats: { tricks: number; points: number }[];
  moments: Moment[];
}

const TITLE = { gain: "watch.biggestWin", trick: "watch.biggestTrick", close: "watch.closestRound" } as const;

function Moments({ moments, players, base }: { moments: Moment[]; players: string[]; base: string }) {
  const t = useT();
  const pair = (team: number) => t("watch.partnership", { a: players[team], b: players[team + 2] });
  const score = (m: Moment) => {
    if (m.kind === "gain") return `+${m.levels}`;
    return m.kind === "trick" ? `+${m.points}` : `${m.points} / 80`;
  };
  return <ul className="moments">{moments.map(m => <li key={m.kind}>
    <a href={`${base}/${m.round}${m.kind === "trick" ? `#t${m.trick}` : ""}`}>
      <small>{t(TITLE[m.kind])}{" · "}{t("me.games.round", { n: m.round })}{m.kind === "trick" && <>{" · "}{t("me.replay.trickN", { n: m.trick })}</>}</small>
      <bdi>{m.kind === "trick" ? players[m.seat] : pair(m.team)}</bdi>
      <b>{score(m)}</b>
    </a></li>)}</ul>;
}

/** A finished game at a glance: its moments, each opening its replay there, and what every player took. */
export default function GameSummary({ summary, players, base }: { summary: Summary | null | undefined; players: string[]; base: string }) {
  const t = useT();
  if (!summary) return null;
  return <>
    <h2 className="sect">{t("watch.keyMoments")}</h2>
    <Moments moments={summary.moments} players={players} base={base} />
    <h2 className="sect">{t("watch.byPlayer")}</h2>
    <table className="by-player">
      <thead><tr><td />
        <th scope="col">{t("watch.tricksWon")}</th><th scope="col">{t("watch.pointsWon")}</th></tr></thead>
      <tbody>{[0, 2, 1, 3].map(seat => <tr key={seat}>
        <th scope="row"><bdi>{players[seat]}</bdi></th>
        <td>{summary.seats[seat].tricks}</td><td>{summary.seats[seat].points}</td>
      </tr>)}</tbody>
    </table>
    <h2 className="sect">{t("me.games.roundsHead")}</h2>
  </>;
}
