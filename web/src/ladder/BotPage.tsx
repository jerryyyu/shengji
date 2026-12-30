import { useEffect } from "react";
import { useT } from "../i18n";
import { BENCHMARK_ID, gamesWon, halfWidth, houseNote, isNew, roundsWon, verdict, whole, type Profile, type Standing } from "./data";
import Scores, { useLive } from "./Live";
import OverTime from "./OverTime";
import Range, { at, type Scale } from "./Range";
import Replays from "./Replays";
import Versus from "./Versus";

function Facts({ standing }: { standing: Standing }) {
  const t = useT();
  const half = halfWidth(standing);
  const share = gamesWon(standing);
  const rounds = standing.rounds_won + standing.rounds_lost;
  const record = `${standing.wins}–${standing.losses}`;
  return <dl className="facts">
    <div><dt>{t("watch.rank")}</dt><dd>{standing.provisional ? "—" : standing.rank ?? "—"}</dd></div>
    <div><dt>{t("watch.rating")}</dt><dd>{whole(standing.rating)}{half && <small> ± {half}</small>}</dd></div>
    <div><dt>{t("watch.gamesWon")}</dt><dd>{share ?? record}{share && <small> {record}</small>}</dd></div>
    <div><dt>{t("watch.roundShare")}</dt><dd>{roundsWon(standing.rounds_won, rounds)}
      {rounds > 0 && <small> {t("watch.ofRounds", { n: rounds })}</small>}</dd></div>
  </dl>;
}

/** What a new bot still needs before it is ranked. */
function Goal({ profile }: { profile: Profile }) {
  const t = useT();
  const { placement_needed: needed, placement_target: target, rounds, partners } = profile;
  if (!needed.rounds && !needed.partners) return <p>{t("watch.awaitFit")}</p>;
  const bars = [
    { name: t("watch.countedRounds"), done: Math.min(rounds, target.rounds), of: target.rounds },
    { name: t("watch.partners"), done: Math.min(partners, target.partners), of: target.partners },
  ];
  return <div className="goal">{bars.map(bar => <label key={bar.name}>{bar.name} <strong>{bar.done} / {bar.of}</strong>
    <progress value={bar.done} max={bar.of} /></label>)}</div>;
}

/** The bot's range drawn against House R56, where there is room; the words above give the same numbers. */
function Picture({ standing, ci95, benchmark }: { standing: Standing; ci95: [number, number]; benchmark: number }) {
  const t = useT();
  const [low, high] = [Math.min(ci95[0], benchmark), Math.max(ci95[1], benchmark)];
  const room = Math.max(8, (high - low) * 0.2);
  const scale: Scale = { low: low - room, high: high + room, benchmark };
  return <div className="scale" aria-hidden="true">
    <span className="axis" /><Range bot={standing} scale={scale} />
    <span className="lab ref" style={{ left: `clamp(56px, ${at(benchmark, scale)}%, 100% - 56px)` }}>{t("watch.r56At", { n: whole(benchmark) })}</span>
    {ci95.map((end, i) => <span key={i} className="lab end" style={{ left: `${at(end, scale)}%` }}>{whole(end)}</span>)}
  </div>;
}

const HEADLINE = { above: "watch.above", close: "watch.close", below: "watch.below" } as const;

/** How good the bot is, against House R56: the page's first answer. */
function Strength({ profile }: { profile: Profile }) {
  const t = useT();
  const { standing, benchmark, bot } = profile;
  if (bot.id === BENCHMARK_ID) return <section className="strength">
    <h2>{t("watch.toBeat")}</h2><p>{t("watch.toBeatNote")}</p>{standing && <Facts standing={standing} />}
  </section>;
  const range = standing?.pinned ? null : standing?.ci95;
  const fresh = isNew(standing);
  return <section className="strength">
    {fresh && <><h2>{t("watch.unranked")}</h2><Goal profile={profile} /></>}
    {!fresh && standing?.ci95 && <h2>{t(HEADLINE[verdict(standing.ci95, benchmark)])}</h2>}
    {standing && range && <>
      <p>{t("watch.between", { a: whole(range[0]), b: whole(range[1]), n: whole(benchmark) })}</p>
      <Picture standing={standing} ci95={range} benchmark={benchmark} />
    </>}
    {standing && standing.rating !== null && <Facts standing={standing} />}
  </section>;
}

export default function BotPage({ profile }: { profile: Profile }) {
  const t = useT();
  const { bot, standing } = profile;
  const note = houseNote(bot.id);
  const live = useLive(profile.live).filter(game => game.seats.some(seat => seat.bot_id === bot.id));
  useEffect(() => { document.title = `${bot.name} · ${t("watch.ladder")} · Sheng Ji`; }, [bot.name, t]);
  return <>
    <div className="intro">
      <h1 className="large-title ladder-title"><bdi>{bot.name}</bdi>{isNew(standing) && <span className="lb-new">{t("watch.newBot")}</span>}</h1>
      {note && <p className="lead">{t(note)}</p>}
    </div>
    <Scores games={live} />
    <Strength profile={profile} />
    <Versus opponents={profile.opponents} partners={profile.partners_met} />
    <OverTime form={profile.form} history={standing?.pinned ? [] : profile.history} benchmark={profile.benchmark} />
    <Replays games={profile.games} botId={bot.id} />
  </>;
}
