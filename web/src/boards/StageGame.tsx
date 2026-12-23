// The game drawn over a board on the Collection's stage: a trick just led,
// the header, the seats and your hand, as a phone's table has them, so a board
// is seen as it is played on. A picture: nothing in it moves, is read out or
// takes a tap, which goes through it to the board.
import type { ReactNode } from "react";
import { Companion, Portrait } from "../companion/Companion";
import { COMPANIONS } from "../companion/look";
import type { CompanionKind } from "../companion/look";
import Card from "../components/Card";
import { useT } from "../i18n";
import type { VarStyle } from "./tokens";

type At = readonly [number, number];
const HAND = ["S9", "SJ", "H3", "C6", "CQ", "CK", "D4", "D8", "D2", "S2", "LJ", "BJ"];
/** Who sits there, their companion, and where their card and it stand on the frame. */
const SEATS = [
  { name: "Mei", kind: "rabbit", team: 0, card: [372, 6], figure: [477, 4] },
  { name: "Ana", kind: "fox", team: 1, card: [55, 129], figure: [66, 166], banker: true },
  { name: "Leo", kind: "dragon", team: 1, card: [689, 129], figure: [743, 166] },
] as const satisfies readonly { name: string; kind: CompanionKind; team: 0 | 1; card: At; figure: At; banker?: true }[];
const YOU = { kind: "bun", figure: [50, 226] } as const;
const FIGURE = 44;
const TRICK: At = [60, 24];

const placed = ([left, top]: At) => ({ left, top });
/** Cards `width` wide, each over the last by `lap`. */
function Cards({ codes, size: [width, lap], at, tag }: { codes: readonly string[]; size: At; at: At; tag?: ReactNode }) {
  const style: VarStyle = { ...placed(at), "--cw": `${width}px`, "--lap": `${-lap}px` };
  return <div className="stage-cards" style={style}>{codes.map((c, n) => <Card key={`${c}${n}`} code={c} />)}{tag}</div>;
}
function Figure({ kind, at, children }: { kind: CompanionKind; at: At; children?: ReactNode }) {
  return <span className="stage-figure" style={placed(at)}><Companion kind={kind} colour={COMPANIONS[kind][0]} size={FIGURE} still idle="rest" />{children}</span>;
}

/** A trick just led by you or, close up, won by your side. */
export function StageGame({ close }: { close: boolean }) {
  const t = useT();
  return (
    <div className="stage-game" aria-hidden="true">
      <div className="stage-pill stage-hud" style={placed([55, 6])}>
        <span><i className="seat-dot t0" />{t("common.us")} 2</span><span className="stage-trump"><b>♦</b>2</span>
        <span><i className="seat-dot t1" />{t("common.them")} 2</span><span className="stage-points"><b>63</b>/80</span>
      </div>
      <div className="stage-pill stage-last" style={placed([55, 44])}>{t("table.lastTrick")}</div>
      <div className="stage-pill stage-round" style={placed([709, 6])}><svg viewBox="0 0 24 24" width="20" height="20"><path d="M4 5.5h16v10H10l-4 3.5v-3.5H4z" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinejoin="round" /></svg></div>
      <div className="stage-pill stage-round" style={placed([757, 6])}>⋯</div>
      {SEATS.map((s) => (
        <div key={s.name} className={`stage-pill stage-seat${"banker" in s ? " on" : ""}`} style={placed(s.card)}>
          {"banker" in s ? <b className="banker-crown">♛</b> : <i className={`seat-dot t${s.team}`} />}<Portrait look={`${s.kind}/${COMPANIONS[s.kind][0]}`} size={22} />{s.name}
        </div>
      ))}
      {SEATS.map((s) => <Figure key={s.name} kind={s.kind} at={s.figure} />)}
      <Figure kind={YOU.kind} at={YOU.figure}><span className="stage-you">{t("common.you")}</span></Figure>
      {close ? <Cards codes={["H9", "H9"]} size={TRICK} at={[585, 108]} />
        : <Cards codes={["SQ", "SQ"]} size={TRICK} at={[374, 168]} tag={<span className="lead-tag">{t("table.leadTag")}</span>} />}
      <Cards codes={HAND} size={[65, 23]} at={[158, 294]} />
    </div>
  );
}
