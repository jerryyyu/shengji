import { useState } from "react";
import { useT, type MessageKey } from "../i18n";
import { BENCHMARK_ID, BENCHMARK_NAME, FEW, gamesWon, roundsWon, whole, type Met } from "./data";

type Column = "games" | "wins" | "rounds" | "rating";
const COLUMNS: Record<Column, MessageKey> = {
  games: "watch.mostGames", wins: "watch.gamesWon", rounds: "watch.roundShare", rating: "watch.rating",
};
const COLUMN_ORDER: Column[] = ["games", "wins", "rounds", "rating"];

const decided = (m: Met) => m.wins + m.losses;
const share = (won: number, of: number) => of ? won / of : -1;
/** Bots met in too few games for a percentage sort after every one that has it. */
const winShare = (m: Met) => decided(m) >= FEW ? m.wins / decided(m) : decided(m) / FEW - 1;
const VALUE: Record<Column, (m: Met) => number> = {
  games: m => m.games, wins: winShare, rounds: m => share(m.rounds_won, m.rounds), rating: m => m.rating ?? -1,
};

/** With this many opponents or partners, the notable ones are named above the table. */
const MANY = 5;
const FIRST = 10;

function notable(met: Met[], beside: boolean): [MessageKey, Met][] {
  if (met.length < MANY) return [];
  const r56 = met.find(m => m.id === BENCHMARK_ID);
  const rest = met.filter(m => m !== r56 && decided(m) >= FEW).sort((a, b) => winShare(a) - winShare(b));
  const picks: [MessageKey, Met][] = r56 ? [[beside ? "watch.withBot" : "watch.againstBot", r56]] : [];
  if (rest.length < 2 || winShare(rest[0]) === winShare(rest[rest.length - 1])) return picks;
  const [lowest, highest] = [rest[0], rest[rest.length - 1]];
  return [...picks, ...(beside
    ? [["watch.bestPartner", highest], ["watch.worstPartner", lowest]] satisfies [MessageKey, Met][]
    : [["watch.toughest", lowest], ["watch.easiest", highest]] satisfies [MessageKey, Met][])];
}

function Record({ met }: { met: Met }) {
  const t = useT();
  const won = gamesWon(met);
  return <><span className="lab">{t("watch.gamesWon")} </span>{won && <b>{won} </b>}<small>{met.wins}–{met.losses}</small></>;
}

function Notable({ picks }: { picks: [MessageKey, Met][] }) {
  const t = useT();
  if (!picks.length) return null;
  return <ul className="hl">{picks.map(([label, m]) => <li key={label}><a href={`/ladder/bots/${m.id}`}>
    <span>{t(label, { bot: BENCHMARK_NAME })}</span><b><bdi>{m.name}</bdi></b>
    <em>{gamesWon(m) ?? `${m.wins}–${m.losses}`}<small>{t("watch.gamesWon")}{gamesWon(m) && ` ${m.wins}–${m.losses}`}</small></em>
  </a></li>)}</ul>;
}

function Row({ met, most }: { met: Met; most: number }) {
  const t = useT();
  const width = (n: number) => ({ width: `${100 * n / most}%` });
  return <tr className={met.id === BENCHMARK_ID ? "mark" : undefined}>
    <th scope="row" className="name"><a href={`/ladder/bots/${met.id}`}><bdi>{met.name}</bdi></a></th>
    <td className="rat"><span className="lab">{t("watch.rating")} </span>{whole(met.rating)}</td>
    <td className="win"><Record met={met} /></td>
    <td className="bars" aria-hidden="true"><span className="wl">
      {met.wins > 0 && <i className="w" style={width(met.wins)} />}{met.losses > 0 && <i className="l" style={width(met.losses)} />}</span></td>
    <td className="rwon"><span className="lab">{t("watch.roundShare")} </span><b>{roundsWon(met.rounds_won, met.rounds)}</b>
      <small> {t("watch.ofRounds", { n: met.rounds })}</small></td>
  </tr>;
}

function Table({ met, beside }: { met: Met[]; beside: boolean }) {
  const t = useT();
  const [sort, setSort] = useState<Column>("games");
  const [all, setAll] = useState(false);
  const rows = met.slice().sort((a, b) => VALUE[sort](b) - VALUE[sort](a) || b.games - a.games);
  const most = Math.max(1, ...met.map(decided));
  const head = (column: Column, name: string) => <th scope="col" className={name} aria-sort={sort === column ? "descending" : undefined}>
    <button type="button" onClick={() => setSort(column)}>{t(column === "games" ? "watch.games" : COLUMNS[column])}</button></th>;
  return <>
    {met.length > 1 && <label className="sorter">{t("watch.sortBy")}{" "}
      <select value={sort} onChange={event => setSort(COLUMN_ORDER.find(c => c === event.target.value) ?? "games")}>
        {COLUMN_ORDER.map(column => <option key={column} value={column}>{t(COLUMNS[column])}</option>)}
      </select></label>}
    <table className="vs">
      <thead><tr>
        <th scope="col" className="name">{t(beside ? "watch.partner" : "watch.opponent")}</th>
        {head("rating", "rat")}{head("wins", "win")}{head("games", "bars")}{head("rounds", "rwon")}
      </tr></thead>
      <tbody>{(all ? rows : rows.slice(0, FIRST)).map(m => <Row key={m.id} met={m} most={most} />)}</tbody>
    </table>
    {rows.length > FIRST && !all && <button type="button" className="more" onClick={() => setAll(true)}>
      {t("watch.showAll", { n: rows.length })}</button>}
  </>;
}

/** The bots this one has played against, or beside, with its team's results. */
export default function Versus({ opponents, partners }: { opponents: Met[]; partners: Met[] }) {
  const t = useT();
  const [beside, setBeside] = useState(false);
  if (!opponents.length && !partners.length) return null;
  const met = beside ? partners : opponents;
  return <>
    <div className="seg main" role="group">{[false, true].map(tab =>
      <button key={String(tab)} type="button" aria-pressed={beside === tab} onClick={() => setBeside(tab)}>
        {t(tab ? "watch.partnersMet" : "watch.opponents")} <span>{(tab ? partners : opponents).length}</span>
      </button>)}</div>
    <Notable picks={notable(met, beside)} />
    {met.length ? <Table key={String(beside)} met={met} beside={beside} /> : <p className="ladder-note">{t("watch.noGames")}</p>}
  </>;
}
