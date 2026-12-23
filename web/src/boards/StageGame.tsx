// The game drawn over a board on the Collection's stage: a trick just led,
// the header, the seats and your hand, as a phone's table has them, so a board
// is seen as it is played on. You are your own companion, or a guest's Bun,
// and a player who turned companions off sees none. A picture: nothing in it moves, is read out or
// takes a tap, which goes through it to the board.
import type { ReactNode } from "react";
import { useAuth } from "../auth";
import { Companion, Portrait } from "../companion/Companion";
import { COMPANIONS, lookId, parseLook } from "../companion/look";
import type { CompanionKind, Look } from "../companion/look";
import { shownAtTable, useCompanionMode } from "../companion/mode";
import { ownLook } from "../companion/own";
import Card from "../components/Card";
import { useT } from "../i18n";
import type { VarStyle } from "./tokens";

type At = readonly [number, number];
const HAND = ["S9", "SJ", "H3", "C6", "CQ", "CK", "D4", "D8", "S2", "D2", "LJ", "BJ"];
/** Who sits there, their companion, and where their card and it stand on the frame. */
const SEATS = [
  { name: "Mei", kind: "rabbit", team: 0, card: [372, 6], figure: [477, 4] },
  { name: "Ana", kind: "fox", team: 1, card: [55, 129], figure: [66, 166], banker: true },
  { name: "Leo", kind: "dragon", team: 1, card: [689, 129], figure: [743, 166] },
] as const satisfies readonly { name: string; kind: CompanionKind; team: 0 | 1; card: At; figure: At; banker?: true }[];
const YOU: At = [50, 226];
/** Your companion where you have no account, and the seat's whose own is yours. */
const SPARE: CompanionKind = "bun";
const plain = (kind: CompanionKind): Look => ({ kind, colour: COMPANIONS[kind][0] });
const FIGURE = 44;
const TRICK: At = [60, 24];

const placed = ([left, top]: At) => ({ left, top });
/** Cards `width` wide, each over the last by `lap`. */
function Cards({ codes, size: [width, lap], at, tag }: { codes: readonly string[]; size: At; at: At; tag?: ReactNode }) {
  const style: VarStyle = { ...placed(at), "--cw": `${width}px`, "--lap": `${-lap}px` };
  return <div className="stage-cards" style={style}>{codes.map((c, n) => <Card key={`${c}${n}`} code={c} />)}{tag}</div>;
}
function Figure({ look, at, children }: { look: Look; at: At; children?: ReactNode }) {
  return <span className="stage-figure" style={placed(at)}><Companion {...look} size={FIGURE} still idle="rest" />{children}</span>;
}

/** A trick just led by you or, close up, won by your side. On felt `lower` px
 *  taller than a phone's your hand stands by its foot and you beside it. */
export function StageGame({ close, lower = 0 }: { close: boolean; lower?: number }) {
  const t = useT();
  const { status, user } = useAuth();
  const account = status === "in" ? user : null;
  const mine = account ? parseLook(ownLook(account)) : plain(SPARE);
  const seats = SEATS.map((s) => ({ ...s, look: plain(s.kind === mine.kind ? SPARE : s.kind) }));
  const figures = shownAtTable(useCompanionMode(account));
  return (
    <div className="stage-game" aria-hidden="true">
      <div className="stage-pill stage-hud" style={placed([55, 6])}>
        <span><i className="seat-dot t0" />{t("common.us")} 2</span><span className="stage-trump"><b>♦</b>2</span>
        <span><i className="seat-dot t1" />{t("common.them")} 2</span><span className="stage-points"><b>65</b>/80</span>
      </div>
      <div className="stage-pill stage-last" style={placed([55, 44])}>{t("table.lastTrick")}</div>
      <div className="stage-pill stage-round" style={placed([709, 6])}><svg viewBox="0 0 24 24" width="20" height="20"><path d="M4 5.5h16v10H10l-4 3.5v-3.5H4z" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinejoin="round" /></svg></div>
      <div className="stage-pill stage-round" style={placed([757, 6])}>⋯</div>
      {seats.map((s) => (
        <div key={s.name} className={`stage-pill stage-seat${"banker" in s ? " on" : ""}`} style={placed(s.card)}>
          {"banker" in s ? <b className="banker-crown">♛</b> : <i className={`seat-dot t${s.team}`} />}<Portrait look={lookId(s.look)} size={22} />{s.name}
        </div>
      ))}
      {/* the close-up's edge cuts through the one at the top */}
      {figures ? seats.filter((s) => !close || s.name !== "Mei").map((s) => <Figure key={s.name} look={s.look} at={s.figure} />) : null}
      {figures ? <Figure look={mine} at={[YOU[0], YOU[1] + lower]}><span className="stage-you">{t("common.you")}</span></Figure> : null}
      {close ? <Cards codes={["H9", "H9"]} size={TRICK} at={[585, 108]} />
        : <Cards codes={["SQ", "SQ"]} size={TRICK} at={[374, 168]} tag={<span className="lead-tag">{t("table.leadTag")}</span>} />}
      <Cards codes={HAND} size={[65, 23]} at={[158, 294 + lower]} />
    </div>
  );
}
