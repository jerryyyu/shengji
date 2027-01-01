import { Fragment, memo } from "react";
import { isRedCode, spokenLabel, SUIT_SYMBOL } from "../components/Card";
import { displayName, useT } from "../i18n";
import type { ReplayFrame } from "../replay/reducer";
import { byRank, linesOf, pairUp, teamOf, type Line, type ShownRound } from "./liveRound";

const JOKER = { BJ: "watch.bigJoker", LJ: "watch.smallJoker" } as const;
const isJoker = (code: string): code is keyof typeof JOKER => code in JOKER;

function Face({ code }: { code: string }) {
  const t = useT();
  const red = isRedCode(code) ? " red" : "";
  if (isJoker(code)) return <span className={`lt-card joker${red}`} role="img" aria-label={spokenLabel(code)}><b>★</b><i>{t(JOKER[code])}</i></span>;
  return <span className={`lt-card${red}`} role="img" aria-label={spokenLabel(code)}><b className={code.length > 2 ? "ten" : undefined}>{code.slice(1)}</b><i>{SUIT_SYMBOL[code[0]]}</i></span>;
}

/** A card in a line of text; `bare` leaves out the suit the line already names. */
export function Short({ code, bare = false }: { code: string; bare?: boolean }) {
  const t = useT();
  if (isJoker(code)) return <span className={isRedCode(code) ? "red" : undefined}>{t(JOKER[code])}</span>;
  if (bare) return <>{code.slice(1)}</>;
  return <>{code.slice(1)}<span className={isRedCode(code) ? "red" : undefined}>{SUIT_SYMBOL[code[0]]}</span></>;
}

function Dot({ seat }: { seat: number }) {
  return <span className={`team-dot t${teamOf(seat)}`} aria-hidden="true" />;
}

/** How many cards lap another in a play, for its cards to share the room. */
const LAPS: string = "--n";

interface SeatProps { shown: ShownRound; at: number; seat: number }
const onTurn = ({ winner, turn }: ReplayFrame, seat: number) => winner === null && turn === seat;

function Seat({ shown, at, seat, place }: SeatProps & { place: number }) {
  const t = useT();
  const { setup } = shown.replay;
  const frame = shown.frames[at];
  const cards = [...frame.trick?.plays.find(play => play.seat === seat)?.cards ?? []].sort(byRank(shown.replay));
  const won = frame.winner === seat;
  return <div className={`lt-seat s${place}${won ? " won" : ""}`}>
    <span className={`lt-name${onTurn(frame, seat) ? " turn" : ""}`}><Dot seat={seat} />
      {seat === setup.banker && <span className="lt-crown" role="img" aria-label={t("me.replay.banker")}>♛</span>}
      <bdi>{displayName(setup.players[seat].name, setup.players[seat].is_bot)}</bdi>{won && !!frame.trickPoints && <b>+{frame.trickPoints}</b>}</span>
    <span className="lt-cards" style={{ [LAPS]: Math.max(1, cards.length - 1) }}>{cards.map((code, i) => <Face key={i} code={code} />)}</span>
  </div>;
}

function Cards({ suit, cards, trumpSuit }: Line & { trumpSuit: string | null }) {
  const bare = (code: string) => suit !== "T" || code[0] === trumpSuit;
  return <span>{pairUp(cards).map((group, i) => <span key={i} className={group.length > 1 ? "pair" : undefined}>
    {group.map((code, j) => <Fragment key={j}>{j > 0 && " "}<Short code={code} bare={bare(code)} /></Fragment>)}</span>)}</span>;
}

// A turn change only moves the highlight. Rebuild the suit lines when the
// seat plays or a different replay supplies the trump and hands.
const HandLines = memo(function HandLines({ hand, replay }: {
  hand: ReplayFrame["hands"][number]; replay: ShownRound["replay"];
}) {
  const { trumpSuit } = replay.setup;
  const marks: Record<string, [string, string | undefined]> = { T: [trumpSuit && trumpSuit !== "NT" ? SUIT_SYMBOL[trumpSuit] : "★", "trump"] };
  return linesOf(hand?.map(card => card.code) ?? [], replay).map(({ suit, cards }) => {
    const [mark, style] = marks[suit] ?? [SUIT_SYMBOL[suit], isRedCode(suit) ? "red" : undefined];
    return <div key={suit} className={cards.length ? undefined : "out"}>
      <span className={style}>{mark}</span><Cards suit={suit} cards={cards} trumpSuit={trumpSuit} /></div>;
  });
});

function Hand({ shown, at, seat }: SeatProps) {
  const { players } = shown.replay.setup;
  const frame = shown.frames[at];
  const hand = frame.hands[seat];
  return <li className={onTurn(frame, seat) ? "turn" : undefined}>
    <p><Dot seat={seat} /><bdi>{displayName(players[seat].name, players[seat].is_bot)}</bdi><span>{hand?.length ?? 0}</span></p>
    <HandLines hand={hand} replay={shown.replay} />
  </li>;
}

/** The green table, drawn from the seat at the `bottom`, the next to play at its left as at every table: each player's name and the cards they put into the trick. */
export function Felt({ shown, at, bottom = 0 }: { shown: ShownRound; at: number; bottom?: number }) {
  const t = useT();
  const { setup } = shown.replay;
  const frame = shown.frames[at];
  const over = frame.kind === "end" ? frame.result : null;
  const names = (team: number) => t("watch.partnership", { a: setup.players[team].name, b: setup.players[team + 2].name });
  if (over) return <div className="lt-felt"><div className="lt-over">
    <strong className={`t${over.winner_team}`}>{t("me.replay.attackers", { n: over.attacker_points })}</strong>
    <span>{names(over.winner_team)}: {t("me.games.won")}{over.level_change > 0 && ` +${over.level_change}`}</span>
  </div></div>;
  return <div className="lt-felt">{setup.players.map(({ seat }) => <Seat key={seat} shown={shown} at={at} seat={seat} place={(bottom - seat + 4) % 4} />)}</div>;
}

/** Everyone's hand by suit, trumps first, with pairs on one tile. */
export function Hands({ shown, at }: { shown: ShownRound; at: number }) {
  return <ul className="lt-hands">{shown.replay.setup.players.map(({ seat }) => <Hand key={seat} shown={shown} at={at} seat={seat} />)}</ul>;
}
