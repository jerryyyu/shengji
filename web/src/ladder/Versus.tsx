import { useState } from "react";
import { useT, type MessageKey } from "../i18n";

/** This bot's results in the rated games it shared with one other bot. */
export interface Met {
  id: string;
  name: string;
  rating: number | null;
  games: number;
  wins: number;
  losses: number;
  rounds: number;
  rounds_won: number;
}
type Column = "rating" | "games" | "wins" | "rounds";

/** Decided games before a bot can be the favorite or the toughest: one or two say nothing. */
const ENOUGH = 3;

const share = (won: number, of: number) => of ? won / of : -1;
const winShare = (m: Met) => share(m.wins, m.wins + m.losses);
const VALUE: Record<Column, (m: Met) => number> = {
  rating: m => m.rating ?? -1, games: m => m.games, wins: winShare, rounds: m => share(m.rounds_won, m.rounds),
};

function Highlights({ met, partners }: { met: Met[]; partners: boolean }) {
  const t = useT();
  const known = met.filter(m => m.wins + m.losses >= ENOUGH).sort((a, b) => winShare(b) - winShare(a) || b.games - a.games);
  const [best, worst] = [known[0], known[known.length - 1]];
  const spread = known.length > 1 && winShare(best) > winShare(worst);
  const picks: [MessageKey, Met | undefined][] = [
    ["watch.mostPlayed", met.reduce((a, b) => b.games > a.games ? b : a)],
    [partners ? "watch.bestPartner" : "watch.favorite", spread ? best : undefined],
    [partners ? "watch.worstPartner" : "watch.toughest", spread ? worst : undefined],
  ];
  return <dl className="versus-picks">{picks.map(([label, m]) => m && <div key={label}>
    <dt>{t(label)}</dt>
    <dd><b><bdi>{m.name}</bdi></b><small>{t("watch.shared", { n: m.games, w: m.wins, l: m.losses })}</small></dd>
  </div>)}</dl>;
}

function Head({ column, label, sort, onSort, wide }: {
  column: Column; label: string; sort: { by: Column; up: boolean }; onSort: (by: Column) => void; wide?: boolean;
}) {
  const on = sort.by === column;
  return <th scope="col" className={wide ? "wide-only" : undefined} aria-sort={on ? sort.up ? "ascending" : "descending" : undefined}>
    <button type="button" onClick={() => onSort(column)}>{label}<span aria-hidden="true">{on ? sort.up ? " ↑" : " ↓" : ""}</span></button>
  </th>;
}

/** The bots this one has played against, or beside, with its team's results. */
export default function Versus({ opponents, partners }: { opponents: Met[]; partners: Met[] }) {
  const t = useT();
  const [beside, setBeside] = useState(false);
  const [sort, setSort] = useState<{ by: Column; up: boolean }>({ by: "games", up: false });
  if (!opponents.length && !partners.length) return null;
  const met = beside ? partners : opponents;
  const rows = met.slice().sort((a, b) => (VALUE[sort.by](a) - VALUE[sort.by](b)) * (sort.up ? 1 : -1));
  const onSort = (by: Column) => setSort(now => ({ by, up: now.by === by && !now.up }));
  return <section className="versus">
    <div className="versus-tabs" role="group">{[false, true].map(tab =>
      <button key={String(tab)} type="button" aria-pressed={beside === tab} onClick={() => setBeside(tab)}>
        {t(tab ? "watch.partnersMet" : "watch.opponents")}
      </button>)}</div>
    {met.length > 0 && <Highlights met={met} partners={beside} />}
    {met.length > 0 && <table className="ladder-table versus-table">
      <thead><tr>
        <th scope="col">{t("watch.bot")}</th>
        <Head column="rating" label={t("watch.rating")} sort={sort} onSort={onSort} wide />
        <Head column="games" label={t("watch.games")} sort={sort} onSort={onSort} />
        <Head column="wins" label={t("watch.wonLost")} sort={sort} onSort={onSort} />
        <th className="wide-only" aria-hidden="true" />
        <Head column="rounds" label={t("watch.roundShare")} sort={sort} onSort={onSort} />
      </tr></thead>
      <tbody>{rows.map(m => <tr key={m.id}>
        <th scope="row"><a href={`/ladder/bots/${m.id}`}><bdi>{m.name}</bdi></a></th>
        <td className="wide-only">{m.rating === null ? "—" : m.rating.toFixed(0)}</td>
        <td>{m.games}</td>
        <td>{m.wins}–{m.losses}</td>
        <td className="wide-only" aria-hidden="true">{m.wins + m.losses > 0 &&
          <span className="versus-bar"><i style={{ flexGrow: m.wins }} /><i style={{ flexGrow: m.losses }} /></span>}</td>
        <td>{Math.round(100 * share(m.rounds_won, m.rounds))}%</td>
      </tr>)}</tbody>
    </table>}
    <p className="ladder-note">{t(beside ? "watch.partnersNote" : "watch.opponentsNote")}</p>
  </section>;
}
