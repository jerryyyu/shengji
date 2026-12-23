// Plays the snow while the globe is shaken: its canvas in the globe and one
// over the felt. Between shakes it holds neither, and has the next one ready.
import type { Live } from "../../types";
import { Fall, drawSnow, readyPictures } from "./draw";
import { DT, R, Snow } from "./model";
import { EMPTIES, clamp } from "./turn";

/** The most device px to a unit, and in the canvas over the felt. */
const SHARP = 6;
const SOFTER = 3;
const MOST = 6e6;
/** A stall is caught up with a few steps a frame. */
const STEPS = 6;

/** The canvas in `host`, put there on its first use. */
function canvasIn(host: HTMLElement | null): HTMLCanvasElement | null {
  if (!host) return null;
  const there = host.querySelector("canvas");
  if (there) return there;
  const canvas = document.createElement("canvas");
  canvas.className = "board-live";
  return host.appendChild(canvas);
}
const levelOf = (name: string): number => Number(name.replace(/\D/g, ""));

/** `parts`: the globe's circle, and the middle of the table. States and acts are named for their level. */
export const snowfall = (parts: { globe: string; felt: string }): Live => ({ part, place }) => {
  let next: Snow | null = null;
  let frame = 0;
  const stop = () => {
    cancelAnimationFrame(frame);
    for (const id of [parts.globe, parts.felt]) {
      const canvas = part(id)?.querySelector("canvas");
      if (canvas) { canvas.width = 0; canvas.height = 0; canvas.style.visibility = "hidden"; }
    }
  };
  /** The canvas over the globe, sharp for this screen. */
  const inGlobe = () => {
    const host = part(parts.globe);
    const canvas = canvasIn(host);
    const pen = canvas?.getContext("2d") ?? null;
    if (!host || !canvas || !pen) return null;
    // px to a unit as the table is drawn here
    const unit = host.getBoundingClientRect().width / (2 * R);
    const px = clamp(unit * (window.devicePixelRatio || 1), 1, SHARP);
    canvas.width = Math.round(2 * R * px);
    canvas.height = canvas.width;
    return { canvas, pen, px: canvas.width / (2 * R) };
  };
  /** The one over the whole felt, wherever its middle is. */
  const overFelt = (sharp: number) => {
    const canvas = canvasIn(part(parts.felt));
    const pen = canvas?.getContext("2d") ?? null;
    const { felt: [x, y, w, h], centre: [cx, cy] } = place();
    if (!canvas || !pen || w <= 0 || h <= 0) return null;
    const px = Math.min(sharp, SOFTER, Math.sqrt(MOST / (w * h)));
    Object.assign(canvas.style, { left: `${x - cx}px`, top: `${y - cy}px`, width: `${w}px`, height: `${h}px` });
    canvas.width = Math.round(w * px);
    canvas.height = Math.round(h * px);
    return { canvas, pen, size: [w, h, px] as const };
  };
  return {
    play: (act) => {
      const level = levelOf(act);
      if (!act.startsWith("shake")) return;
      const snow = next?.level === level && next.t === 0 ? next : new Snow(level);
      next = null;
      const globe = inGlobe();
      if (!globe) return;
      const over = overFelt(globe.px);
      const fall = new Fall(level === EMPTIES ? 1.6 : 1);
      const draw = () => {
        drawSnow(globe.pen, snow, globe.px);
        if (over) fall.draw(over.pen, snow.t * 1000, over.size);
      };
      draw();
      for (const c of [globe.canvas, over?.canvas]) if (c) c.style.visibility = "visible";
      let ran = 0;
      let last = performance.now();
      const tick = (now: number) => {
        ran += Math.min(100, now - last) / 1000;
        last = now;
        let steps = 0;
        for (; snow.t + DT <= ran && steps < STEPS; steps++) snow.step();
        if (steps > 0) draw();
        frame = requestAnimationFrame(tick);
      };
      frame = requestAnimationFrame(tick);
    },
    rest: (state) => {
      stop();
      if (next?.level !== levelOf(state)) next = new Snow(levelOf(state));
      readyPictures();
    },
  };
};
