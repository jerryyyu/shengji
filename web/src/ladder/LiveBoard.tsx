import { useEffect, useState } from "react";
import { useT } from "../i18n";
import { nextSpeed, saveSpeed, savedSpeed, type Speed } from "../watch/playback";
import Scores from "./Live";
import { LEVELS, type LiveGame } from "./data";
import { Felt, Hands } from "./LiveTable";
import { Share, Timeline, Tricks } from "./RoundParts";
import { countRounds, frameMs, readRound, teamOf, tricksOf, watchable, type ShownRound, type Trick } from "./liveRound";

/** How long a finished round's result stays before the next one plays. */
export const RESULT_MS = 5000;
/** The attackers' bar runs past the 80 points they need. */
const BAR_POINTS = 120;

const still = () => typeof matchMedia === "function" && matchMedia("(prefers-reduced-motion: reduce)").matches;

/** The round after the one shown: the game's newest finished round while it is played, its last one
 *  after that, and then another game's. Null when there is none yet. */
async function readNext(shown: ShownRound | null, games: LiveGame[], signal: AbortSignal): Promise<ShownRound | null | "wait"> {
  const game = shown && games.find(({ id }) => id === shown.game);
  if (shown && game) return game.round - 1 > shown.round ? readRound(game.id, game.round - 1, signal) : "wait";
  const played = shown && !shown.last ? await countRounds(shown.game, signal) : 0;
  const final = shown && played > shown.round ? await readRound(shown.game, played, signal) : null;
  return final ?? readFirst(watchable(games), signal);
}

/** The first game whose newest finished round can be read. */
async function readFirst(games: LiveGame[], signal: AbortSignal): Promise<ShownRound | null> {
  for (const { id, round } of games) {
    const shown = await readRound(id, round - 1, signal).catch(() => null);
    if (shown || signal.aborted) return shown;
  }
  return null;
}

/** Plays rounds one after another: the frame on the table, and the controls that move it.
 *  While it plays, a finished round's result stays `RESULT_MS` and then the next round opens;
 *  a failed read is tried again with the next list of games. */
function usePlayback(games: LiveGame[]) {
  const [shown, setShown] = useState<ShownRound | null>(null);
  const [asked, setAsked] = useState(false);
  const [at, setAt] = useState(0);
  const [playing, setPlaying] = useState(() => !still());
  const [speed, setSpeed] = useState<Speed>(savedSpeed);
  const end = shown ? shown.frames.length - 1 : 0;
  const done = playing && at === end;
  useEffect(() => {
    if (shown && !done) return;
    const controller = new AbortController();
    const read = () => {
      readNext(shown, games, controller.signal).then(next => {
        if (controller.signal.aborted || next === "wait") return;
        setShown(next);
        setAt(0);
      }).catch(() => {}).finally(() => { if (!controller.signal.aborted) setAsked(true); });
    };
    if (!shown) { read(); return () => controller.abort(); }
    const timer = window.setTimeout(read, RESULT_MS);
    return () => { controller.abort(); window.clearTimeout(timer); };
  }, [shown, done, games]);
  useEffect(() => {
    if (!shown || !playing || at >= end) return;
    const timer = window.setTimeout(() => setAt(at + 1), frameMs(shown.frames[at], speed));
    return () => window.clearTimeout(timer);
  }, [shown, playing, at, end, speed]);
  const toggle = () => {
    if (at === end) { setAt(0); setPlaying(true); } else setPlaying(!playing);
  };
  const faster = () => { const next = nextSpeed(speed); setSpeed(next); saveSpeed(next); };
  return { shown, asked, at, setAt, end, playing, toggle, speed, faster };
}

function Icon({ d }: { d: string }) {
  return <svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true"><path fill="currentColor" d={d} /></svg>;
}
const ICON = {
  back: "M5 5h3v14H5zM20 5v14L9 12z", forward: "M16 5h3v14h-3zM4 5v14l11-7z",
  play: "M7 4v16l13-8z", pause: "M6 5h4v14H6zM14 5h4v14h-4z",
  again: "M12 4a8 8 0 1 0 8 8h-2.6A5.4 5.4 0 1 1 12 6.6V10l5.5-4.5L12 1z",
};

function Points({ shown, at }: { shown: ShownRound; at: number }) {
  const t = useT();
  const { players, banker } = shown.replay.setup;
  const side = 1 - teamOf(banker ?? 0);
  const points = shown.frames[at].attackerPoints;
  return <div className="lt-points">
    <p><span>{t("howto.points.attackers")} <b className={`t${side}`}>{t("watch.partnership", { a: players[side].name, b: players[side + 2].name })}</b></span>
      <strong>{points} / 80</strong></p>
    <div role="img" aria-label={t("roundend.pointsLabel", { n: points })}>
      <span className={`t${side}`} style={{ width: `${Math.min(100, 100 * points / BAR_POINTS)}%` }} />
    </div>
  </div>;
}

function Race({ shown }: { shown: ShownRound }) {
  const t = useT();
  const { players, levels } = shown.replay.setup;
  return <section className="lt-panel">
    <h3>{t("watch.race")}</h3>
    {levels.map((level, team) => <div key={team} className={`lt-race t${team}`}>
      <p><span className={`team-dot t${team}`} aria-hidden="true" />
        <span>{t("watch.partnership", { a: players[team].name, b: players[team + 2].name })}</span><b>{level}</b></p>
      <ol aria-hidden="true">{LEVELS.map((step, i) =>
        <li key={step} className={`${i <= LEVELS.indexOf(level) ? "on" : ""}${step === level ? " now" : ""}`}>{step}</li>)}</ol>
    </div>)}
  </section>;
}

type Playback = ReturnType<typeof usePlayback>;

function Controls({ shown, tricks, play }: { shown: ShownRound; tricks: Trick[]; play: Playback }) {
  const t = useT();
  const { at, setAt, end, playing, toggle, speed, faster } = play;
  const trick = tricks.find(one => one.at >= at)?.no;
  const running = playing && at < end;
  const paused = at === end ? ICON.again : ICON.play;
  return <div className="lt-controls">
    <button type="button" aria-label={t("watch.back")} onClick={() => setAt(tricks.filter(one => one.from < at).pop()?.from ?? 0)}><Icon d={ICON.back} /></button>
    <button type="button" className="go" aria-label={t(running ? "watch.pause" : "watch.resume")} onClick={toggle}><Icon d={running ? ICON.pause : paused} /></button>
    <button type="button" aria-label={t("watch.forward")} onClick={() => setAt(tricks.find(one => one.from > at)?.from ?? end)}><Icon d={ICON.forward} /></button>
    <button type="button" aria-label={t("watch.speed", { n: speed })} onClick={faster}>{speed}×</button>
    <Share href={`/ladder/games/${shown.game}/${shown.round}${trick ? `#t${trick}` : ""}`} />
  </div>;
}

/** The games being played: one of them on the table, one round behind, and the rest as scoreboards. */
export default function LiveBoard({ games }: { games: LiveGame[] }) {
  const t = useT();
  const play = usePlayback(games);
  const { shown, asked, at, setAt } = play;
  if (!shown) {
    if (!games.length) return null;
    // the table's place is kept while its round is read, so nothing below it jumps
    const waiting = !asked && watchable(games).length > 0;
    return <><h2 className="sect">{t("watch.liveNow")}</h2>{waiting ? <div className="lt-felt" aria-busy="true" /> : <Scores games={games} />}</>;
  }
  const tricks = tricksOf(shown);
  return <>
    <div className="sect-head">
      <h2 className="sect">{t("watch.liveNow")}</h2>
      <a href={`/ladder/games/${shown.game}`}>{t("me.games.round", { n: shown.round })}</a>
      <p>{t("watch.behind")}</p>
    </div>
    <div className="lt">
      <div className="lt-main">
        <Felt shown={shown} at={at} />
        <Hands shown={shown} at={at} />
        <Points shown={shown} at={at} />
        <Timeline frames={shown.frames.length} tricks={tricks} at={at} go={setAt} />
        <Controls shown={shown} tricks={tricks} play={play} />
      </div>
      <div className="lt-side">
        <Race shown={shown} />
        <section className="lt-panel">
          <h3>{t("watch.tricks")}</h3>
          <Tricks names={shown.replay.setup.players.map(player => player.name)} tricks={tricks} at={at} go={setAt} />
        </section>
        <Scores games={games.filter(({ id }) => id !== shown.game)} />
      </div>
    </div>
  </>;
}
