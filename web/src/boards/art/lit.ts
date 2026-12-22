// Window props lit from within: a second copy of a prop's own drawing with
// its surfaces repainted, laid over the still one to fade in. The surface that
// holds the light runs from a hot core to its own edge; nothing is drawn
// outside the prop.
import { drawn, radial } from "../drawing";
import { fade, fadeOut } from "../moves";
import { WINDOWS, WINDOW_BOX } from "../slots";
import type { Part, Row, WindowId } from "../types";

/** The order the props answer in: clockwise from the upper left. */
const CLOCKWISE = ["window-tl", "window-tr", "window-br", "window-bl"] as const satisfies readonly WindowId[];
export const LIT_IDS = CLOCKWISE.map((at) => `lit-${at}`);

/** A prop's drawing, at the size it is drawn in its window. */
export const inWindow = (body: string): string => `<g transform="scale(.8)">${body}</g>`;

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

function litProp(at: WindowId, { body, light, colours, over = "" }: Lit): Part {
  const [x, y] = WINDOWS[at];
  const half = WINDOW_BOX / 2;
  const relit = inWindow(body).replace(/(fill|stroke)="(#[0-9a-f]{6})"/g, (all, paint: string, colour: string) => (colour in colours ? `${paint}="${colours[colour]}"` : all));
  const { src } = drawn([-half, -half, WINDOW_BOX, WINDOW_BOX], light + relit + over);
  return { id: `lit-${at}`, at: "centre", box: [x - half, y - half, WINDOW_BOX, WINDOW_BOX], src };
}
/** The four lit props, as parts of the widget that lights them. */
export const litProps = (props: Readonly<Record<WindowId, Lit>>): Part[] => CLOCKWISE.map((at) => litProp(at, props[at]));

/** One after another: the first at `from`, each `apart` ms after the last and `ms` long. */
export const lightUp = (from: number, apart: number, ms: number): Record<string, Row[]> =>
  Object.fromEntries(LIT_IDS.map((id, n) => [id, fade(from + apart * n, ms)]));
export const goDark = (apart: number, ms: number): Record<string, Row[]> =>
  Object.fromEntries(LIT_IDS.map((id, n) => [id, fadeOut(apart * n, ms)]));

/** Paper over a candle: the gradient `url(#paper)`. */
export const PAPER_LIGHT = radial("paper", [[0, "#fff6d6"], [0.3, "#ffc27c"], [0.65, "#f25a34"], [1, "#b52a20"]]);
