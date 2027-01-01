import { useMemo, useState, type ReactNode } from "react";
import { displayName, useT } from "../i18n";
import { Felt, Hands } from "../ladder/LiveTable";
import { tricksOf, type ShownRound, type Trick } from "../ladder/liveRound";
import { Share, Timeline, Tricks } from "../ladder/RoundParts";
import { usePhoneTable } from "../phoneLayout";
import { tapHandlers } from "../tap";
import { Transport, type TransportProps } from "./Transport";
import type { Loaded } from "./WatchScreen";
import { handAt } from "./playback";
import "../ladder/live.css";
import "./panel.css";

/** The round with one frame a beat, so the panel and the table step together. A trick begins on the lift before
 *  its lead, as a shared link opens it: the felt is clear there and the leader is next to play. */
function byBeat({ replay, beats, doc }: Loaded): { shown: ShownRound; tricks: Trick[] } {
  const opens = (i: number) => beats[i].kind === "lift" && beats[i].trickNo !== beats[i - 1]?.trickNo;
  const frames = beats.map((beat, i) => ({
    ...replay.frames[beat.frame], hands: [0, 1, 2, 3].map(seat => handAt(replay, beat, seat)),
    ...(opens(i) && { trick: null, winner: null, trickPoints: null, turn: beat.liftSeat }),
  }));
  const tricks = tricksOf({ frames: replay.frames, replay }).map(trick => {
    const own = beats.flatMap((beat, i) => beat.trickNo === trick.no && beat.kind !== "end" ? [i] : []);
    return { ...trick, from: own[0], at: own[own.length - 1] };
  });
  return { shown: { game: doc.table, round: doc.round ?? 0, last: !!doc.last, replay, frames }, tricks };
}

interface PanelProps {
  loaded: Loaded;
  /** The beat on the table. */
  at: number;
  /** The seat drawn at the bottom. */
  seat: number;
  go: (at: number) => void;
  transport: Omit<TransportProps, "back" | "forward">;
  /** The button that shows the buried cards, once they are buried. */
  kitty: ReactNode;
  /** The replay's own address, when it has one to share. */
  href: string | null;
}

/** Everyone's hand beside a smaller table, or the round trick by trick, with a line to drag through it.
 *  A phone shows one of the two at a time. */
export default function WatchPanel({ loaded, at, seat, go, transport, kitty, href }: PanelProps) {
  const t = useT();
  const phone = usePhoneTable();
  const [tab, setTab] = useState<"hands" | "tricks">("hands");
  const { shown, tricks } = useMemo(() => byBeat(loaded), [loaded]);
  const names = shown.replay.setup.players.map(player => displayName(player.name, player.is_bot));
  const now = tricks.filter(trick => trick.from <= at).pop();
  // a trick is gone to at its lead, the beat after the lift that begins it
  const lead = (trick: Trick) => trick.from + 1;
  const previous = tricks.filter(trick => lead(trick) < at).pop();
  const next = tricks.find(trick => trick.from > at);
  return <div className="lt wp">
    <Felt shown={shown} at={at} bottom={seat} />
    <div className="wp-kitty">{kitty}</div>
    <aside className="wp-side">
      {phone && <div className="wp-seg" role="tablist" aria-label={t("watch.view")}>
        {(["hands", "tricks"] as const).map(name => <button key={name} type="button" role="tab" aria-selected={tab === name}
          {...tapHandlers(() => setTab(name))}>{t(name === "hands" ? "watch.hands" : "watch.trickList")}</button>)}
      </div>}
      {(!phone || tab === "hands") && <Hands shown={shown} at={at} />}
      {(!phone || tab === "tricks") && <Tricks names={names} tricks={tricks} at={at} go={from => go(from + 1)} />}
    </aside>
    <div className="wp-bar">
      <Transport {...transport} back={() => go(previous ? lead(previous) : 0)} forward={() => go(next ? lead(next) : shown.frames.length - 1)} />
      <Timeline frames={shown.frames.length} tricks={tricks} at={at} go={go} />
      {href && <Share href={now ? `${href}#t${now.no}` : href} />}
    </div>
  </div>;
}
