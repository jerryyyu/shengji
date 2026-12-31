import type { CSSProperties } from "react";
import { isRedCode, spokenLabel, SUIT_SYMBOL } from "../components/Card";
import { useT } from "../i18n";
import { byRank, linesOf, pairUp, teamOf, type ShownRound } from "./liveRound";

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

/** The green table: each player's name and the cards they put into the trick. */
export function Felt({ shown, at }: { shown: ShownRound; at: number }) {
  const t = useT();
  const { setup } = shown.replay;
  const frame = shown.frames[at];
  const over = frame.kind === "end" ? frame.result : null;
  const names = (team: number) => t("watch.partnership", { a: setup.players[team].name, b: setup.players[team + 2].name });
  if (over) return <div className="lt-felt"><div className="lt-over">
    <strong className={`t${over.winner_team}`}>{t("me.replay.attackers", { n: over.attacker_points })}</strong>
    <span>{names(over.winner_team)}: {t("me.games.won")}{over.level_change > 0 && ` +${over.level_change}`}</span>
  </div></div>;
  const turn = frame.winner === null ? frame.turn : null;
  return <div className="lt-felt">{setup.players.map(({ seat, name }) => {
    const played = frame.trick?.plays.find(play => play.seat === seat);
    const won = frame.winner === seat;
    const lap = { "--n": Math.max(1, (played?.cards.length ?? 1) - 1) } as CSSProperties;
    return <div key={seat} className={`lt-seat s${seat}${won ? " won" : ""}`}>
      <span className={`lt-name${turn === seat ? " turn" : ""}`}><Dot seat={seat} />
        {seat === setup.banker && <span className="lt-crown" role="img" aria-label={t("me.replay.banker")}>♛</span>}
        <bdi>{name}</bdi>{won && !!frame.trickPoints && <b>+{frame.trickPoints}</b>}</span>
      <span className="lt-cards" style={lap}>{[...played?.cards ?? []].sort(byRank(shown.replay)).map((code, i) => <Face key={i} code={code} />)}</span>
    </div>;
  })}</div>;
}

/** Everyone's hand by suit, trumps first, with pairs on one tile. */
export function Hands({ shown, at }: { shown: ShownRound; at: number }) {
  const { setup } = shown.replay;
  const frame = shown.frames[at];
  const trumps = setup.trumpSuit && setup.trumpSuit !== "NT" ? SUIT_SYMBOL[setup.trumpSuit] : "★";
  return <ul className="lt-hands">{setup.players.map(({ seat, name }) => {
    const codes = (frame.hands[seat] ?? []).map(card => card.code);
    return <li key={seat} className={frame.winner === null && frame.turn === seat ? "turn" : undefined}>
      <p><Dot seat={seat} /><bdi>{name}</bdi><span>{codes.length}</span></p>
      {linesOf(codes, shown.replay).map(({ suit, cards }) => <div key={suit} className={cards.length ? undefined : "out"}>
        <span className={suit === "T" ? "trump" : isRedCode(suit) ? "red" : undefined}>{suit === "T" ? trumps : SUIT_SYMBOL[suit]}</span>
        <span>{pairUp(cards).map((group, i) => <span key={i} className={group.length > 1 ? "pair" : undefined}>
          {group.map((code, j) => <span key={j}>{j > 0 && " "}<Short code={code} bare={suit !== "T" || code[0] === setup.trumpSuit} /></span>)}
        </span>)}</span>
      </div>)}
    </li>;
  })}</ul>;
}
