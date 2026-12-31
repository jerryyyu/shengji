import { useEffect } from "react";
import { useT } from "../i18n";
import { CompareWith } from "./Compare";
import { BENCHMARK_ID, BENCHMARK_NAME, gamesWon, halfWidth, houseNote, isNew, perMove, roundsWon, verdict, whole, type Profile, type Standing, type Thinking } from "./data";
import Scores, { useLive } from "./Live";
import OverTime from "./OverTime";
import Range, { at, type Scale } from "./Range";
import Replays from "./Replays";
import Versus from "./Versus";

/** The bot's numbers; before its first rating, only its time per move. */
function Facts({ standing, thinking }: { standing: Standing | null; thinking: Thinking | null }) {
  const t = useT();
  const time = thinking && <div><dt>{t("watch.perMove")}</dt><dd>{perMove(thinking)}</dd></div>;
  if (standing && standing.rating !== null) return <dl className="facts"><Record standing={standing} />{time}</dl>;
  return time && <dl className="facts">{time}</dl>;
}

function Record({ standing }: { standing: Standing }) {
  const t = useT();
  const half = halfWidth(standing);
  const share = gamesWon(standing);
  const rounds = standing.rounds_won + standing.rounds_lost;
  const record = `${standing.wins}–${standing.losses}`;
  return <>
    <div><dt>{t("watch.rank")}</dt><dd>{standing.provisional ? "—" : standing.rank ?? "—"}</dd></div>
    <div><dt>{t("watch.rating")}</dt><dd>{whole(standing.rating)}{half && <small> ± {half}</small>}</dd></div>
    <div><dt>{t("watch.gamesWon")}</dt><dd>{share ?? record}{share && <small> {record}</small>}</dd></div>
    <div><dt>{t("watch.roundShare")}</dt><dd>{roundsWon(standing.rounds_won, rounds)}
      {rounds > 0 && <small> {t("watch.ofRounds", { n: rounds })}</small>}</dd></div>
  </>;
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
    <span className="lab ref" style={{ left: `clamp(56px, ${at(benchmark, scale)}%, 100% - 56px)` }}>{t("watch.ratedAt", { bot: BENCHMARK_NAME, n: whole(benchmark) })}</span>
    {ci95.map((end, i) => <span key={i} className="lab end" style={{ left: `${at(end, scale)}%` }}>{whole(end)}</span>)}
  </div>;
}

const HEADLINE = { above: "watch.above", close: "watch.close", below: "watch.below" } as const;

/** A new bot's progress to a rank, or where a ranked one stands against House R56. */
function Headline({ profile }: { profile: Profile }) {
  const t = useT();
  const { standing, benchmark } = profile;
  if (!standing || standing.provisional) return <><h2>{t("watch.unranked")}</h2><Goal profile={profile} /></>;
  return standing.ci95 && <h2>{t(HEADLINE[verdict(standing.ci95, benchmark)], { bot: BENCHMARK_NAME })}</h2>;
}

/** An estimated rating's range; a fixed rating has none. */
function Likely({ standing, benchmark }: { standing: Standing; benchmark: number }) {
  const t = useT();
  const { ci95, pinned } = standing;
  if (pinned || !ci95) return null;
  return <>
    <p>{t("watch.between", { bot: BENCHMARK_NAME, a: whole(ci95[0]), b: whole(ci95[1]), n: whole(benchmark) })}</p>
    <Picture standing={standing} ci95={ci95} benchmark={benchmark} />
  </>;
}

/** How good the bot is: the page's first answer. */
function Strength({ profile }: { profile: Profile }) {
  const t = useT();
  const { standing, benchmark, bot } = profile;
  const best = bot.id === BENCHMARK_ID;
  return <section className="strength">
    {best ? <><h2>{t("watch.toBeat")}</h2><p>{t("watch.toBeatNote")}</p></> : <Headline profile={profile} />}
    {standing && <Likely standing={standing} benchmark={benchmark} />}
    <Facts standing={standing} thinking={profile.thinking} />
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
    <CompareWith profile={profile} />
    <Versus opponents={profile.opponents} partners={profile.partners_met} />
    <OverTime form={profile.form} history={standing?.pinned ? [] : profile.history} benchmark={profile.benchmark} />
    <Replays games={profile.games} botId={bot.id} />
  </>;
}
