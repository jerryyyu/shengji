import { useState } from "react";
import { useLocale, useT, type MessageKey } from "../i18n";
import { BENCHMARK_NAME, FEW, whole, type Day, type Decided } from "./data";

/** The line averages this many games, and is drawn once there are enough of them to have a shape. */
const WINDOW = 10;
const LINE_FROM = 15;
const DAYS = 7;
/** House Standard's fixed rating: opponents averaging less are drawn pale. */
const WEAKER = 1000;

/** Which bots a game was against. One not rated yet leaves the pair without a mean. */
type Against = "stronger" | "weaker" | "new";
const AGAINST: Record<Against, { label: MessageKey; mark: string }> = {
  stronger: { label: "watch.vsStronger", mark: "" }, weaker: { label: "watch.vsWeaker", mark: "easy" },
  new: { label: "watch.vsNew", mark: "new" },
};
const GROUPS: Against[] = ["stronger", "weaker", "new"];
function against({ opponents_rating: rating }: Decided): Against {
  if (rating === null) return "new";
  return rating < WEAKER ? "weaker" : "stronger";
}
const points = (xy: [number, number][]) => xy.map(([x, y]) => `${x},${100 - y}`).join(" ");

function Split({ form }: { form: Decided[] }) {
  const t = useT();
  return <p className="split">{GROUPS.map(group => {
    const games = form.filter(game => against(game) === group);
    const won = games.filter(game => game.won).length;
    return games.length > 0 && <span key={group}><i className={AGAINST[group].mark} />
      {t(AGAINST[group].label)} <b>{won}–{games.length - won}</b></span>;
  })}</p>;
}

function WinLine({ form }: { form: Decided[] }) {
  const t = useT();
  const line = form.flatMap((_, i): [number, number][] => i < WINDOW - 1 ? [] :
    [[100 * (i + 0.5) / form.length, 100 * form.slice(i - WINDOW + 1, i + 1).filter(game => game.won).length / WINDOW]]);
  const label = t("watch.winLine", { a: whole(line[0][1]), b: whole(line[line.length - 1][1]) });
  return <div className="plot" role="img" aria-label={label}>
    <svg viewBox="0 0 100 100" preserveAspectRatio="none">
      {[0, 50, 100].map(y => <line key={y} className={y === 50 ? "e" : "g"} x1="0" x2="100" y1={y} y2={y} />)}
      <polyline className="p" points={points(line)} />
    </svg>
    {[100, 50, 0].map(y => <span key={y} className="y" style={{ top: `${100 - y}%` }}>{y}%</span>)}
  </div>;
}

/** The newest games in order, a tall mark for each won. */
function Wins({ form }: { form: Decided[] }) {
  const t = useT();
  const lined = form.length >= LINE_FROM;
  const alone = lined ? "" : " alone";
  return <>
    <Split form={form} />
    {lined && <WinLine form={form} />}
    <div className={"marks" + alone} aria-hidden="true">{form.map(game =>
      <span key={game.id}><i className={`${game.won ? "w" : "l"} ${AGAINST[against(game)].mark}`} /></span>)}</div>
    <p className={"cap" + alone} style={lined ? undefined : { maxWidth: `${34 * form.length}px` }}>
      <span>{t(lined ? "watch.lastGamesLine" : "watch.lastGames", { n: form.length })}</span><span>{t("watch.newest")}</span></p>
  </>;
}

function Ratings({ history, benchmark }: { history: Day[]; benchmark: number }) {
  const t = useT();
  const locale = useLocale();
  const ratings = history.map(day => day.rating);
  const [low, high] = [Math.min(benchmark, ...ratings), Math.max(benchmark, ...ratings)];
  const y = (rating: number) => 100 * (rating - low) / (high - low || 1);
  const [first, last] = [history[0], history[history.length - 1]];
  const x = (at: number) => 100 * (at - first.at) / (last.at - first.at || 1);
  const day = (at: number) => new Date(at * 1000).toLocaleDateString(locale, { month: "short", day: "numeric", timeZone: "UTC" });
  const top = (rating: number) => ({ top: `${100 - y(rating)}%` });
  return <>
    <p className="split">{t("watch.ratingAllows")}</p>
    <div className="plot rate" role="img" aria-label={`${whole(first.rating)} → ${whole(last.rating)}`}>
      <svg viewBox="0 0 100 100" preserveAspectRatio="none">
        <line className="r" x1="0" x2="100" y1={100 - y(benchmark)} y2={100 - y(benchmark)} />
        <polyline className="p" points={points(history.map(d => [x(d.at), y(d.rating)]))} />
      </svg>
      <span className="y" style={top(high)}>{whole(high)}</span><span className="y" style={top(low)}>{whole(low)}</span>
      <span className="ref" style={top(benchmark)}>{BENCHMARK_NAME}</span>
      <span className="end" style={top(last.rating)}>{whole(last.rating)}</span>
    </div>
    <p className="cap"><span>{day(first.at)}</span><span>{day(last.at)}</span></p>
  </>;
}

/** Games won lately and, from the seventh day, the daily rating: a switch between them once there are both. */
export default function OverTime({ form, history, benchmark }: { form: Decided[]; history: Day[]; benchmark: number }) {
  const t = useT();
  const [rating, setRating] = useState(false);
  const wins = form.length >= FEW && <Wins form={form} />;
  const days = history.length >= DAYS && <Ratings history={history} benchmark={benchmark} />;
  const winsTitle = form.length >= LINE_FROM ? "watch.wonOverTime" : "watch.wonAndLost";
  if (wins && days) return <>
    <h2 className="sect">{t("watch.overTime")}</h2>
    <div className="seg" role="group">{[false, true].map(view =>
      <button key={String(view)} type="button" aria-pressed={rating === view} onClick={() => setRating(view)}>
        {t(view ? "watch.rating" : "watch.gamesWon")}</button>)}</div>
    <div className="time">{rating ? days : wins}</div>
  </>;
  if (!wins && !days) return null;
  return <><h2 className="sect">{t(wins ? winsTitle : "watch.ratingByDay")}</h2><div className="time">{wins || days}</div></>;
}
