import { useEffect, useState } from "react";
import { useLocale, useT } from "../i18n";
import { ago, BENCHMARK_NAME, gamesWon, halfWidth, houseNote, readTopPlayers, roundsWon, verdict, whole, type BoardData, type Standing } from "./data";
import Range, { at, type Scale } from "./Range";

/** A rank as the Leaderboard draws it: the top three on medal discs. */
function Rank({ bot }: { bot: Standing }) {
  if (bot.provisional || bot.rank === null) return <span className="lb-rank">—</span>;
  return <span className={bot.rank <= 3 ? `lb-rank top medal-${bot.rank}` : "lb-rank"}>{bot.rank}</span>;
}

/** One bot. pages.py writes the same cells for a reader whose script has not run. */
function Row({ bot, scale, live }: { bot: Standing; scale: Scale; live: boolean }) {
  const t = useT();
  const locale = useLocale();
  const note = houseNote(bot.id);
  const half = halfWidth(bot);
  const share = gamesWon(bot);
  const rounds = bot.rounds_won + bot.rounds_lost;
  const last = bot.last_played === null ? "—" : ago(bot.last_played, Date.now() / 1000, locale);
  return <tr className={bot.pinned ? "mark" : undefined}>
    <td className="rk"><Rank bot={bot} /></td>
    <th scope="row" className="name"><a href={`/ladder/bots/${bot.id}`}><bdi>{bot.name}</bdi></a>{note && <small>{t(note)}</small>}</th>
    <td className="chart"><Range bot={bot} scale={scale} /></td>
    <td className="rate"><b>{whole(bot.rating)}</b>{half && <small> ± {half}</small>}</td>
    <td className="win"><span className="lab">{t("watch.gamesWon")} </span>{share && <b>{share} </b>}
      <small>{bot.wins + bot.losses ? `${bot.wins}–${bot.losses}` : "—"}</small></td>
    <td className="rwon"><span className="lab">{t("watch.roundShare")} </span><b>{roundsWon(bot.rounds_won, rounds)}</b>
      {rounds > 0 && <small> {t("watch.ofRounds", { n: rounds })}</small>}</td>
    <td className="last">{live ? <span className="playing"><i className="live-dot" />{t("watch.live")}</span> : last}</td>
  </tr>;
}

/** The best people's average rating, read on its own so that a slow answer never holds the standings back. */
function useTopPlayers(): number | null {
  const [rating, setRating] = useState<number | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    readTopPlayers(controller.signal).then(top => {
      if (!controller.signal.aborted) setRating(top);
    }).catch(() => { /* the standings are whole without this row */ });
    return () => controller.abort();
  }, []);
  return rating;
}

/** Where the best people stand among the bots: a mark to read against, with no rank. */
function People({ rating, scale }: { rating: number; scale: Scale }) {
  const t = useT();
  const left = (x: number) => ({ left: `${at(x, scale)}%` });
  return <tr className="people">
    <td className="rk"><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="8" r="4" /><path d="M4 20c0-4.4 3.6-7 8-7s8 2.6 8 7z" /></svg></td>
    <th scope="row" className="name">{t("watch.topPlayers")}<small>{t("watch.topPlayersNote")}</small></th>
    <td className="chart"><span className="rng" aria-hidden="true">
      <i className="r56" style={left(scale.benchmark)} /><i className="dot" style={left(rating)} /></span></td>
    <td className="rate"><b>~{whole(rating)}</b></td>
    <td className="win" /><td className="rwon" /><td className="last" />
  </tr>;
}

/** Who is ahead of House R56, in a sentence. */
function Verdict({ bots, benchmark }: { bots: Standing[]; benchmark: number }) {
  const t = useT();
  const placed = bots.filter(bot => !bot.pinned && bot.ci95);
  const those = (want: string) => placed.filter(bot => bot.ci95 && verdict(bot.ci95, benchmark) === want);
  const ahead = those("above");
  const close = those("close").length;
  if (!placed.length) return null;
  const lead = () => {
    if (!ahead.length) return t("watch.noneAhead", { bot: BENCHMARK_NAME });
    if (ahead.length === 1) return t("watch.oneAhead", { a: ahead[0].name, bot: BENCHMARK_NAME });
    return ahead.length === 2 ? t("watch.twoAhead", { a: ahead[0].name, b: ahead[1].name, bot: BENCHMARK_NAME })
      : t("watch.manyAhead", { n: ahead.length, bot: BENCHMARK_NAME });
  };
  return <p>{lead()}{close > 0 && <> {t("watch.tooClose", { n: close })}</>}</p>;
}

/** The ranked bots' ranges set the scale, so one new bot's wide range cannot flatten them. */
function scaleOf(ranked: Standing[], benchmark: number, people: number | null): Scale {
  const ends = [...ranked.flatMap(bot => bot.ci95 ?? []), ...(people === null ? [] : [people])];
  const [low, high] = [Math.min(benchmark, ...ends), Math.max(benchmark, ...ends)];
  const room = Math.max(10, (high - low) * 0.05);
  return { low: low - room, high: high + room, benchmark };
}

function Table({ data, people, playing }: { data: BoardData; people: number | null; playing: Set<string | undefined> }) {
  const t = useT();
  const ranked = data.bots.filter(bot => !bot.provisional);
  const fresh = data.bots.filter(bot => bot.provisional);
  const scale = scaleOf(ranked, data.benchmark, people);
  const ahead = people === null ? 0 : ranked.filter(bot => (bot.rating ?? 0) >= people).length;
  const row = (bot: Standing) => <Row key={bot.id} bot={bot} scale={scale} live={playing.has(bot.id)} />;
  return <table className="st">
    <thead><tr>
      <th scope="col" className="rk">#</th><th scope="col" className="name">{t("watch.bot")}</th>
      <th scope="col" className="chart"><div><span style={{ left: `${at(data.benchmark, scale)}%` }}>{BENCHMARK_NAME}</span></div></th>
      <th scope="col" className="rate">{t("watch.rating")}</th><th scope="col" className="win">{t("watch.gamesWon")}</th>
      <th scope="col" className="rwon">{t("watch.roundShare")}</th><th scope="col" className="last">{t("watch.lastPlayed")}</th>
    </tr></thead>
    <tbody>{ranked.slice(0, ahead).map(row)}{people !== null && <People rating={people} scale={scale} />}{ranked.slice(ahead).map(row)}</tbody>
    {fresh.length > 0 && <tbody>
      <tr className="grp-tr"><th colSpan={7} scope="rowgroup">{t("watch.newGroup")}</th></tr>
      {fresh.map(row)}
    </tbody>}
  </table>;
}

export default function Standings({ data }: { data: BoardData }) {
  const t = useT();
  const locale = useLocale();
  const { bots, benchmark, fit } = data;
  const topPlayers = useTopPlayers();
  const playing = new Set(data.live.flatMap(game => game.seats.map(seat => seat.bot_id)));
  return <>
    <div className="sect-head"><h2 className="sect">{t("watch.standings")}</h2>
      <Verdict bots={bots.filter(bot => !bot.provisional)} benchmark={benchmark} /></div>
    {!bots.length && <p className="ladder-note">{t("watch.noRatings")}</p>}
    {bots.length > 0 && <>
      <ul className="key">
        <li><i className="k-r56" />{t("watch.ratedAt", { bot: BENCHMARK_NAME, n: whole(benchmark) })}</li>
        <li><i className="k-low" />{t("watch.lowEnd")}</li>
        <li><i className="k-dot" />{t("watch.rating")}</li>
      </ul>
      <Table data={data} people={topPlayers} playing={playing} />
      {topPlayers !== null && <p className="ladder-note">{t("watch.peopleNote")}</p>}
      <p className="ladder-note">{t("watch.gameNote")} {t("watch.rankNote")}{fit && <> {t("watch.updated", {
        at: new Date(fit.at * 1000).toLocaleString(locale, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }) })}</>}</p>
    </>}
  </>;
}
