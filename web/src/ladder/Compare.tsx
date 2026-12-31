import { useEffect, type ReactNode } from "react";
import { useLocale, useT, type MessageKey } from "../i18n";
import { BENCHMARK_ID, BENCHMARK_NAME, gamesWon, halfWidth, isNew, perMove, roundsWon, whole, type Decided, type Met, type Profile, type Standing } from "./data";

const MEETINGS = 10;
const page = (id: string) => `/ladder/bots/${id}`;

function Won({ met }: { met: { wins: number; losses: number } | null | undefined }) {
  if (!met) return <>—</>;
  const share = gamesWon(met);
  return <>{share ?? `${met.wins}–${met.losses}`}{share && <small> {met.wins}–{met.losses}</small>}</>;
}

function Rating({ standing }: { standing: Standing | null }) {
  const half = standing && halfWidth(standing);
  return <>{whole(standing?.rating ?? null)}{half && <small> ± {half}</small>}</>;
}

const ROWS: [MessageKey, (bot: Profile) => ReactNode][] = [
  ["watch.rank", ({ standing }) => isNew(standing) ? "—" : standing?.rank],
  ["watch.rating", ({ standing }) => <Rating standing={standing} />],
  ["watch.gamesWon", ({ standing }) => <Won met={standing} />],
  ["watch.roundShare", ({ standing }) => standing ? roundsWon(standing.rounds_won, standing.rounds_won + standing.rounds_lost) : "—"],
  ["watch.againstBot", ({ opponents }) => <Won met={opponents.find(met => met.id === BENCHMARK_ID)} />],
  ["watch.perMove", ({ thinking }) => perMove(thinking) ?? "—"],
];

/** The games the two played, newest first, each from the first bot's side. */
function Meetings({ games, partner }: { games: Decided[]; partner: (id: string) => string }) {
  const t = useT();
  const locale = useLocale();
  return <div className="grp">{games.map(game => <a key={game.id} className="rp mine" href={`/ladder/games/${game.id}`}>
    <span className={game.won ? "res won" : "res"}>{t(game.won ? "me.games.won" : "me.games.lost")}</span>
    <span className="txt"><span className="dim">{t("watch.with")}</span> <bdi>{game.partners.map(partner).join()}</bdi></span>
    <small>{new Date(game.at * 1000).toLocaleString(locale, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })}</small>
  </a>)}</div>;
}

/** Two bots side by side, then what happened when they met. */
export default function Compare({ one, two }: { one: Profile; two: Profile }) {
  const t = useT();
  const names = `${one.bot.name} ${t("me.games.vs")} ${two.bot.name}`;
  useEffect(() => { document.title = `${names} · ${t("watch.ladder")} · Sheng Ji`; }, [names, t]);
  const against = one.opponents.find(met => met.id === two.bot.id);
  const beside = one.partners_met.find(met => met.id === two.bot.id);
  const games = one.form.filter(game => game.opponents.includes(two.bot.id)).slice(-MEETINGS).reverse();
  const partner = (id: string) => one.partners_met.find(met => met.id === id)?.name ?? id;
  const meetings: [MessageKey, Met | undefined][] = [["watch.againstBot", against], ["watch.withBot", beside]];
  return <>
    <h1 className="large-title ladder-title">{names}</h1>
    <table className="cmp">
      <thead><tr><td />{[one, two].map(({ bot }) => <th key={bot.id} scope="col"><a href={page(bot.id)}><bdi>{bot.name}</bdi></a></th>)}</tr></thead>
      <tbody>{ROWS.map(([row, cell]) => <tr key={row}>
        <th scope="row">{t(row, { bot: BENCHMARK_NAME })}</th><td>{cell(one)}</td><td>{cell(two)}</td></tr>)}</tbody>
    </table>
    <h2 className="sect"><bdi>{one.bot.name}</bdi></h2>
    <dl className="facts met">{meetings.map(([label, met]) => <div key={label}>
      <dt>{t(label, { bot: two.bot.name })}</dt><dd><Won met={met} /></dd></div>)}</dl>
    {games.length > 0 && <><h2 className="sect">{t("watch.meetings")}</h2><Meetings games={games} partner={partner} /></>}
  </>;
}

/** Opens this bot beside another it has met. */
export function CompareWith({ profile }: { profile: Profile }) {
  const t = useT();
  const met = new Map([...profile.opponents, ...profile.partners_met].map(({ id, name }) => [id, name]));
  if (!met.size) return null;
  const names = [...met].sort(([, a], [, b]) => a.localeCompare(b));
  return <label className="compare">{t("watch.compareWith")}{" "}
    <select value="" onChange={event => location.assign(`${page(profile.bot.id)}?vs=${event.target.value}`)}>
      <option value="" disabled>—</option>
      {names.map(([id, name]) => <option key={id} value={id}>{name}</option>)}
    </select></label>;
}
