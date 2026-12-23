// Window props lit from within: a second copy of a prop's own drawing with
// its surfaces repainted, laid over the still one to fade in. The surface that
// holds the light runs from a hot core to its own edge; nothing is drawn
// outside the prop.
import { apart, drawn, radial } from "../drawing";
import { fade, fadeOut } from "../moves";
import { WINDOW_BOX } from "../slots";
import type { Part, Row, Still, WindowId } from "../types";

/** The order the props answer in: clockwise from the upper left. */
const CLOCKWISE = ["window-tl", "window-tr", "window-br", "window-bl"] as const satisfies readonly WindowId[];
export const LIT_IDS = CLOCKWISE.map((at) => `lit-${at}`);

/** A prop's drawing, at the size it is drawn in its window. */
export const inWindow = (body: string): string => `<g transform="scale(.8)">${body}</g>`;

type Shade = (shape: string) => boolean;
const HALF = WINDOW_BOX / 2;
/** A prop in its window, its shapes that `shade` names being its shadow, and how it hops: `foot` px below the window's middle it stands, and how high it goes. */
export function windowProp(at: WindowId, body: string, shade: Shade, [foot, up]: readonly [number, number]): Still {
  const [shadow, prop] = apart(body, shade).map((half) => drawn([-HALF, -HALF, WINDOW_BOX, WINDOW_BOX], inWindow(half)));
  return { at, ...prop, hop: { id: at, foot: [0, foot], up, shadow: shadow.src } };
}

export interface Lit {
  /** The prop as it is drawn unlit. */
  body: string;
  /** The gradients `colours` names. */
  light: string;
  /** Each colour of the unlit drawing that changes, and what it becomes. */
  colours: Readonly<Record<string, string>>;
  /** Drawn over the lit prop, in the window's own px. */
  over?: string;
}

function litProp(at: WindowId, { body, light, colours, over = "" }: Lit, shade: Shade): Part {
  const relit = inWindow(apart(body, shade)[1]).replace(/(fill|stroke)="(#[0-9a-f]{6})"/g, (all, paint: string, colour: string) => (colour in colours ? `${paint}="${colours[colour]}"` : all));
  return { id: `lit-${at}`, at, ...drawn([-HALF, -HALF, WINDOW_BOX, WINDOW_BOX], light + relit + over) };
}
/** The four lit props, less the shadows `shade` names, as parts of the widget that lights them. */
export const litProps = (props: Readonly<Record<WindowId, Lit>>, shade: Shade): Part[] => CLOCKWISE.map((at) => litProp(at, props[at], shade));

/** One after another: the first at `from`, each `apart` ms after the last and `ms` long. */
export const lightUp = (from: number, apart: number, ms: number): Record<string, Row[]> =>
  Object.fromEntries(LIT_IDS.map((id, n) => [id, fade(from + apart * n, ms)]));
export const goDark = (apart: number, ms: number): Record<string, Row[]> =>
  Object.fromEntries(LIT_IDS.map((id, n) => [id, fadeOut(apart * n, ms)]));

/** Paper over a candle: the gradient `url(#paper)`. */
export const PAPER_LIGHT = radial("paper", [[0, "#fff6d6"], [0.3, "#ffc27c"], [0.65, "#f25a34"], [1, "#b52a20"]]);
