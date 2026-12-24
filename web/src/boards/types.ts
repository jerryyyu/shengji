// What a table board is made of. A board is data: its entry in
// `registry.ts` and one art module (`BoardArt`) loaded when it is drawn.
// Every drawing is a picture address (an imported .svg, or `drawing.ts`'s
// `svg`), so no board carries markup or code into the page.
//
// Units are the board's own: px on the 844 x 390 phone table, scaled up
// together on a tablet or desktop.

export interface Names { en: string; zh: string; hant: string }

/** `free`; `sold`, one App Store product (`productOf`); or `soon`, still
 *  being made: shown to nobody but an account the server gives it to look at
 *  (`previewed`), and no product, whether its art is here or not. */
export type Sale = "free" | "sold" | "soon";

/** The colours a board gives the table; one it leaves out stays Classic's. */
export interface BoardTokens {
  /** The mat's radial gradient, centre to edge; the last is the page's ground too. */
  mat: readonly [string, string, string];
  /** `r, g, b` under every pill and tag on the table. */
  ink: string;
  /** The header and seat pills' opacity. */
  pillAlpha?: number;
  /** Secondary text drawn straight on the mat. */
  textDim?: string;
  /** CSS background layers over the mat's gradient. */
  surface?: string;
  /** The colour of the shade round the mat's edge. */
  vignette?: string;
  /** The ground of the LEAD tag, which may sit on centre art. */
  tag?: string;
  /** The 升级 emblem's colour; `transparent` where centre art takes its place. */
  emblem?: string;
  /** Card back: top, bottom, border. */
  cardBack?: readonly [string, string, string];
  /** The lines crossed over it, white unless the back is pale. */
  cardBackLine?: string;
  /** A CSS background drawn 64 x 58 behind every companion, where one could match the mat. */
  companionLight?: string;
}

/** x, y, width, height. */
export type Box = readonly [number, number, number, number];

/** A picture mirrored across and down where it is -1: one drawing for four corners. */
export type Flip = readonly [1 | -1, 1 | -1];
type CornerId = "tl" | "tr" | "bl" | "br";

/** Light lying on the whole mat, under all else: a see-through picture repeated both ways. A board's own CSS (`.board-floor`)
 *  says where a table keeps it bare. */
export interface Floor {
  src: string;
  /** Its width and height, in board units. */
  tile: readonly [number, number];
  /** The point of it that lies on the middle of the trick cross. */
  from: readonly [number, number];
  /** How much of the picture's own light shows, 0 to 1. */
  strength: number;
}

/** A free window beside the trick cross, by its corner of the table. */
export type WindowId = "window-tl" | "window-tr" | "window-bl" | "window-br";

/** A still drawing under the cards. Its box is measured from its anchor:
 *  `centre` is the middle of the trick cross; `tl` to `br` are the corners of
 *  the centre art zone (518 x 218 on the phone table); `top` is the middle of
 *  the table's top edge; `ground` is the middle of the trick cross too, for what
 *  runs on past every edge of the table, under all else; `zone` ignores
 *  the box and covers that zone. The four `window-` anchors stand between the
 *  seats, where no play, tag or seat reaches a prop within `WINDOW_R` of one
 *  (`slots.ts`): a prop is drawn about its own middle, (0, 0). */
export interface Still {
  at: "ground" | "centre" | "top" | "tl" | "tr" | "bl" | "br" | "zone" | WindowId;
  box: Box;
  src: string;
  flip?: Flip;
  opacity?: number;
  hop?: Hop;
}

/** One act where a thing stands, as the runner plays it. */
export interface Poke { act: Act; pose?: Pose }

export type PropId = WindowId | `prop-${string}`;
/** A small still thing that hops when it is tapped (`props.ts`), once, in place. */
export interface Hop {
  id: PropId;
  /** Where it stands, measured as its drawing is: it squashes about this. */
  foot: readonly [number, number];
  /** How high, in px: the heavier the less. */
  up: number;
  /** Its shadow, a picture of the same box, which stays on the table. */
  shadow?: string;
  /** It is in the air, and has none. */
  floats?: true;
  /** What else goes up with it, as `slot/part`; one in a window takes all that widgets draw there. */
  over?: string;
}

/** A spot on a board that takes a tap: a widget's slot, or a thing that hops. */
export type TapId = SlotId | PropId;

/** Where a widget sits: the top edge, the upper right corner, the floor at
 *  the right, the left wall (`slots.ts` holds their places). */
export type SlotId = "E" | "R" | "F" | "L";

/** A place for a widget, in board units: across from a safe edge or from the
 *  middle of the trick cross, and down from the felt's top. */
export interface Spot {
  /** What its middle's `x` is measured from: in from that side's safe edge, or
   *  to the right of the cross's middle, which holds it beside the centre art at every width. */
  side: "left" | "right" | "centre";
  x: number;
  /** For one placed from the cross's middle: how far in from the right safe
   *  edge its own right side always stays, on a table too narrow for `x`. */
  inFrom?: number;
  /** Its middle, from the felt's top. */
  y: number;
  /** The drawing's width and height, and the area a tap may land in, about the same middle. */
  draw: readonly [number, number];
  hit: readonly [number, number];
  /** The middle of the spark that says it can be tapped, in the drawing. */
  spark: readonly [number, number];
  /** Companions walk round it; the others are low or on the wall, and one may stand before them. */
  solid: boolean;
}

/** The table as drawn, in board units, measured from the widget's slot box. */
export interface Place {
  /** The felt's top left corner and size. */
  felt: Box;
  /** The middle of the trick cross. */
  centre: readonly [number, number];
  /** The middle of a free window, which stands lower on a phone. */
  window: (id: WindowId) => readonly [number, number];
}

/** One moving part. `box` is in its slot's px, or px from the middle of the
 *  trick cross, of the window or from the corner of the centre art zone it is `at`; one at the `zone`
 *  itself, in px of the phone's 518 x 218, goes with that zone's own size. A part inside another moves with it, its
 *  box still measured from the same corner. */
export interface Part {
  id: string;
  box: Box;
  /** The point it turns and scales about, in the box's own frame; its middle by default. */
  origin?: readonly [number, number];
  at?: "centre" | "zone" | CornerId | WindowId;
  /** The small thing it lies on, where a table that stands that elsewhere must take this along (boards.css). */
  on?: PropId;
  /** The play that lies beside it on a table larger than a phone's, yours or the top seat's, or only a `wide` one of three
   *  cards or more: its picture burns low while that is down (newyear.css). */
  beside?: `${"yours" | "top"}${"" | " wide"}`;
  /** The parts inside it show only within its box, or within the circle in it. */
  clip?: "box" | "round";
  src?: string;
  flip?: Flip;
  /** What it is drawn as in place of that on a table larger than a phone's, for one at the `zone`. */
  large?: { box: Box; src: string };
  /** A tile laid over the whole box, thinning to nothing at its edge (`.board-cloth`). */
  cloth?: string;
  /** Words painted in the box in the player's own script, one line about its middle and as tall as the box; `only`, one
   *  character of them, where it stands among the rest whatever the font's widths. */
  words?: { text: Names; ink: string; glow?: string; only?: number };
  parts?: readonly Part[];
}

/** One moment of a part: the time in ms, then a CSS `transform` and an
 *  `opacity`, null where the moment leaves it alone, and the ease from it to
 *  the next where that is not the act's. Nothing else animates. */
export type Row = readonly [ms: number, transform: string | null, opacity?: number | null, ease?: string];
export type Rows = readonly Row[] | ((at: Place) => readonly Row[]);

/** A part's still look; a part not named is untransformed and opaque. One of another
 *  widget's, as `R/warm`, is this widget's alone to place, in every state. */
export type Pose = Readonly<Record<string, { transform?: string; opacity?: number }>>;

/** One animation of a widget. */
export interface Act {
  /** When it is over and the next tap or cue is answered. A part whose rows
   *  run on past it plays them out behind whatever comes next, and an act that
   *  moves that part takes it from where it is and as bright as it is. */
  ms: number;
  /** Between one row and the next; `ease-in-out` by default. */
  ease?: string;
  /** By part: this widget's, or as `E/bulbs` another's that no act of its own moves. */
  rows: Readonly<Record<string, Rows>>;
  /** Under Reduce Motion: the pose held for a moment in place of the move
   *  (none: the widget goes straight to its next state). */
  still?: { pose: Pose; ms: number };
}

/** What a widget answers. `won`: your team won the round, once its result
 *  has closed; `trick20`: your team took a trick worth 20 or more; `deal`: a
 *  new hand is being dealt; `sparked`: another widget of the board set it off
 *  (`Step.sparks`). */
export type Cue = "tap" | "won" | "trick20" | "deal" | SetOff;
/** How another widget sets something off: on to its next state, on to it and
 *  lit (`glow`), or only its light out (`dim`). */
export type SetOff = "sparked" | "glow" | "dim";

/** The act played and the state after it. */
export interface Answer { act: string; to: string }
/** Something a widget sets off partway through an act: another widget, or a
 *  fixture, which answers in the state it is in (one with nothing to answer
 *  stays as it is) and sets off no other. */
export interface Spark {
  to: SlotId | FixtureId;
  /** `sparked`, unless it says. */
  how?: SetOff;
  /** Ms into the act, or how to tell from where the middle of that thing
   *  stands, in board units from this widget's slot box. */
  at: number | ((middle: readonly [number, number], place: Place) => number);
}
export interface Step extends Answer {
  sparks?: readonly Spark[];
  /** A flourish of the moment though it leaves something changed: come while another act plays, it is let go. */
  passing?: true;
}

/** A still state and what it answers each cue with. */
export interface WidgetState {
  pose: Pose;
  on: Partial<Record<Exclude<Cue, SetOff>, Step>> & Partial<Record<SetOff, Answer>>;
}

export interface Widget {
  slot: SlotId;
  /** Where this board's drawing needs a place or size of its own; the slot's otherwise. */
  spot?: Spot;
  /** Spoken in the Collection; never drawn. */
  names: Names;
  /** It lights the centre art, and its board's Collection tile with it (`tile.ts`): from how it starts, by what a tap there plays. */
  heroCentre?: true;
  /** For one whose act ends as it began: how many ms into it that tile rests. */
  heroFrom?: number;
  /** What else it sets going: a tap on the centre art plays it. */
  plays?: readonly ["centre"];
  still?: string;
  parts: readonly Part[];
  /** The state at a new table. */
  start: string;
  /** Its state at a new table in Spring Festival, which a new deal then leaves alone. */
  festive?: string;
  states: Readonly<Record<string, WidgetState>>;
  acts: Readonly<Record<string, Act>>;
  /** For one with many layers: a part runs only as long as its own rows, which
   *  end as its next state stands, and one at no opacity takes no layer. */
  lean?: true;
  /** What code draws into its parts while an act plays, where rows cannot. */
  live?: Live;
  /** Ms after an act ends before the next tap is answered. */
  cooldown: number;
  /** For one that fills in steps: a tap made too soon is kept and played next,
   *  so quick taps each count. Left out, it is ignored: a double tap must not
   *  switch something on and off again. */
  keepsTap?: boolean;
}

/** Draws for one widget, in elements it puts in the widget's own parts. */
export type Live = (host: { part: (id: string) => HTMLElement | null; place: () => Place }) => {
  /** The act of that name starts now. */
  play: (act: string) => void;
  /** Nothing plays, in this state: it draws nothing, holds nothing, and may ready the next act. */
  rest: (state: string) => void;
};

export type FixtureId = `fixture-${string}`;
/** A small thing on the board with a state of its own that widgets change, as
 *  they play: a lily pad whose flower is open or closed. A tap on it only
 *  makes it hop. It
 *  answers being set off; one that comes mid-act waits, one at most. */
export interface Fixture extends Pick<Widget, "start" | "states" | "acts"> {
  id: FixtureId;
  /** What its parts' boxes are measured from. */
  at: "centre" | "tl" | "tr" | "bl" | "br";
  hop?: Hop;
  parts: readonly Part[];
}

export interface BoardArt {
  /** Pictures laid over the whole mat, under all else: a CSS background. They load with the art, not with the page. */
  ground?: string;
  /** The mat's weave: a grey tile, pressed into the table's own felt (`.board[data-cloth]`). */
  cloth?: string;
  still: readonly Still[];
  /** Drawn over the still art and under every widget. */
  fixtures?: readonly Fixture[];
  widgets: readonly Widget[];
  floor?: Floor;
  /** What crosses the middle of its Collection tile as that lights, and is on nothing else: parts at the `centre`, and their
   *  rows, over by `TILE_MS`. `under`, beneath the parts of the widget that lights it. */
  passes?: { parts: readonly Part[]; rows: Readonly<Record<string, readonly Row[]>>; under?: true };
}

/** How a board is drawn: `table`, the table's own colours and layout, with
 *  widgets for those shown them (`own.ts`); `undrawn`, no art yet, so it is
 *  never drawn, sold or put in use; `art`. */
export type Drawn =
  | { kind: "table"; load: () => Promise<{ default: BoardArt }> }
  | { kind: "undrawn" }
  | { kind: "art"; tokens: BoardTokens; load: () => Promise<{ default: BoardArt }> };

export interface Board {
  id: string;
  sale: Sale;
  names: Names;
  drawn: Drawn;
}
