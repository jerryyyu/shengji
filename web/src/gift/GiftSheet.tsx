import { useEffect, useId, useRef, useState } from "react";
import type { CSSProperties } from "react";
import { useAuth } from "../auth";
import { openCollectionItem } from "../home/route";
import { useT } from "../i18n";
import { useModalHost } from "../modalHosts";
import { prefersReducedMotion } from "../motion";
import { useOpenDialog } from "../useOpenDialog";
import { open, snowfall } from "./opening";
import { BOARD, PICTURES } from "./pictures";
import type { Picture } from "./pictures";
import "./gift.css";
import "./art/paper.css";

const layout = ({ box: [left, top, width, height], about }: Picture): CSSProperties => (
  { left, top, width, height, ...(about ? { transformOrigin: `${about[0] - left}px ${about[1] - top}px` } : {}) });

/** One picture of the scene, moved by its name (opening.ts). */
function Drawn({ part }: { part: Picture }) {
  const slow = part.id.startsWith("slow") ? { "data-slow": part.id } : { "data-part": part.id };
  return <img {...slow} className={part.hidden ? "gift-later" : undefined} src={part.src} alt="" draggable={false} style={layout(part)} />;
}
const some = (keep: (p: Picture) => boolean) => PICTURES.filter(keep).map((p) => <Drawn key={p.id} part={p} />);
const BEHIND = new Set(["bg", "glow"]);

/** The box in the snow: the sky, the board between the box's two halves, then what lies and flies before it. */
const SCENE = (
  <>
    {some((p) => BEHIND.has(p.id))}
    <div className="gift-half" data-part="back">{some((p) => p.of === "back")}</div>
    <Drawn part={BOARD} />
    <div className="gift-half" data-part="front">{some((p) => p.of === "front")}</div>
    {some((p) => !p.of && !BEHIND.has(p.id))}
  </>
);

type Phase = "closed" | "opening" | "open";

/** The gift: a letter to the player on a wrapped box, Open, then the board it
 *  held and the way to it. A tap while it opens stands it open. Closing it
 *  at any time keeps the board. */
export default function GiftSheet({ onClose }: { onClose: () => void }) {
  const t = useT();
  const { user } = useAuth();
  const dialog = useRef<HTMLDialogElement>(null);
  const gift = useRef<HTMLDivElement>(null);
  useModalHost(dialog);
  useOpenDialog(dialog, ".gift-act");
  const line = useId();
  const [phase, setPhase] = useState<Phase>("closed");
  const finish = useRef<(() => void) | null>(null);
  const opened = phase === "open";
  useEffect(() => { if (gift.current && phase !== "opening" && !prefersReducedMotion()) snowfall(gift.current); }, [phase]);
  useEffect(() => () => finish.current?.(), []);

  const settle = () => { finish.current?.(); finish.current = null; setPhase("open"); };
  const press = () => {
    if (phase === "opening") settle();
    else if (phase === "closed" && gift.current) {
      setPhase("opening");
      finish.current = open(gift.current, prefersReducedMotion(), () => { finish.current = null; setPhase("open"); });
    }
  };
  const act = () => {
    if (!opened) { press(); return; }
    onClose();
    openCollectionItem("parlour");
  };
  return (
    <dialog ref={dialog} className="modal-backdrop gift-backdrop" role="dialog" aria-modal="true" aria-labelledby={line}
            onCancel={(e) => { e.preventDefault(); onClose(); }}>
      <div ref={gift} className="gift" data-phase={phase}>
        <button type="button" className="gift-x" aria-label={t("home.giftClose")} onClick={onClose} />
        <div className="gift-box" aria-hidden="true" onClick={press}><div className="gift-scene" data-fades="">{SCENE}</div></div>
        <div id={line} className="gift-head" aria-live="polite" data-fades="">
          {/* the name is text: a player chose it */}
          <div className="gift-card" data-part="card" aria-hidden={opened}>
            <p className="gift-dear">{t("home.giftDear", { name: user?.name_shown ?? "" })}</p>
            <p>{t("home.giftBody")}</p>
            <p className="gift-team">{t("home.giftTeam")}</p>
          </div>
          <h2 className="gift-title" data-part="title" aria-hidden={!opened}>{t("home.giftBoard")}</h2>
        </div>
        <button type="button" className="btn gold gift-act" onClick={act}>{t(opened ? "home.giftSee" : "home.giftOpen")}</button>
      </div>
    </dialog>
  );
}
