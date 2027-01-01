import { useEffect, useRef } from "react";
import { useT } from "../i18n";
import { useCopy } from "./copied";
import { Short } from "./LiveTable";
import { teamOf, type Trick } from "./liveRound";

/** Copies a link to a replay, and says so. */
export function Share({ href }: { href: string }) {
  const t = useT();
  const [copied, copy] = useCopy();
  return <button type="button" onClick={() => copy(new URL(href, location.href).href)} aria-live="polite">{t(copied ? "watch.copied" : "watch.share")}</button>;
}

/** The round as a line to drag along, a mark where each trick's points were won. */
export function Timeline({ frames, tricks, at, go }: { frames: number; tricks: Trick[]; at: number; go: (at: number) => void }) {
  const t = useT();
  const end = frames - 1;
  const place = (frame: number) => `${100 * frame / end}%`;
  const no = tricks.find(trick => trick.at >= at)?.no ?? tricks.length;
  return <div className="lt-time">
    <input type="range" min={0} max={end} value={at} onChange={event => go(Number(event.target.value))}
      aria-label={t("watch.timeline")} aria-valuetext={t("me.replay.trickN", { n: no })} />
    {tricks.filter(trick => trick.points > 0).map(trick => <span key={trick.no} aria-hidden="true"
      className={`lt-mark t${teamOf(trick.winner)}`} style={{ left: place(trick.at), height: 4 + trick.points * 0.4 }} />)}
    <span className="lt-track" aria-hidden="true"><span style={{ width: place(at) }} /></span>
    <span className="lt-knob" aria-hidden="true" style={{ left: place(at) }} />
  </div>;
}

/** Cards of a winning play a phone has room for beside the winner's name. */
const PHONE_CARDS = 2;

/** The tricks played, each with its winner, winning cards and points; a tap goes to one. */
export function Tricks({ names, tricks, at, go }: { names: string[]; tricks: Trick[]; at: number; go: (at: number) => void }) {
  const t = useT();
  const list = useRef<HTMLOListElement>(null);
  const now = tricks.filter(trick => trick.from <= at).length - 1;
  // The list alone scrolls to the trick on the table; the page stays where the reader put it.
  useEffect(() => {
    const row = list.current?.children[Math.max(0, now - 2)];
    if (list.current && row instanceof HTMLElement) list.current.scrollTop = row.offsetTop;
  }, [now]);
  return <ol className="lt-tricks" ref={list} aria-label={t("watch.tricks")}>{tricks.map(({ no, from, at: ends, winner, points, cards }, i) => <li key={no}>
    <button type="button" onClick={() => go(from)} aria-current={i === now ? "step" : undefined} className={ends > at && i !== now ? "later" : undefined}>
      <span className="no">{no}</span>
      <span className="who"><span className={`team-dot t${teamOf(winner)}`} aria-hidden="true" />{names[winner]}</span>
      <span className="cards">{cards.map((code, j) => <span key={j} className={cards.length > PHONE_CARDS + 1 && j >= PHONE_CARDS ? "extra" : undefined}><Short code={code} /></span>)}
        {cards.length > PHONE_CARDS + 1 && <span className="count" aria-hidden="true">+{cards.length - PHONE_CARDS}</span>}</span>
      <b>{points > 0 && `+${points}`}</b>
    </button>
  </li>)}</ol>;
}
