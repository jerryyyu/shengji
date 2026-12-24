// The ring a player's board puts round their picture, drawn on
// a 40 x 40 square about a picture 22 across, with the origin at its middle.
// At a table it plays once as its player sits down and once for each round
// their team wins (rings.css), and it rests as drawn; loaded once somebody has one.
import type { CSSProperties, ReactNode } from "react";
import { MOON_RING } from "./moon/ring";
import "./rings.css";

/** A part's own custom properties and turning point, beside the standard styles. */
const own = (style: CSSProperties & Record<`--${string}`, string | number>): CSSProperties => style;

type Stops = readonly (readonly [string, string])[];
const Glow = ({ id, stops }: { id: string; stops: Stops }) => (
  <defs><radialGradient id={id}>{stops.map(([at, colour]) => <stop key={at} offset={at} stopColor={colour} />)}</radialGradient></defs>
);

const WINTER = (
  <>
    <circle r="11.7" fill="none" stroke="#a9d2f5" strokeWidth="2.2"/>
    <circle r="11.7" fill="none" stroke="#f4faff" strokeWidth="0.79"/>
    <g>
      <path d="M-9.8 -8.4Q-9.4 -14 -4.6 -13.6Q-1.4 -17.2 3 -14.4Q8.6 -15 9.8 -8.4Q5.4 -12.4 0 -12.6Q-5.4 -12.4 -9.8 -8.4Z" fill="#ffffff"/>
      <path d="M-9.8 -8.4Q-5.4 -12.4 0 -12.6Q5.4 -12.4 9.8 -8.4Q5.4 -11.4 0 -11.6Q-5.4 -11.4 -9.8 -8.4Z" fill="#c6d9ee"/>
      <circle className="ring-fl" style={own({ "--i": 0, "--dx": "1.2px" })} cx="13.6" cy="-8" r="1" fill="#ffffff"/>
      <circle className="ring-fl" style={own({ "--i": 1, "--dx": "-1.2px" })} cx="-13.8" cy="-9" r="1" fill="#ffffff"/>
      <circle className="ring-fl" style={own({ "--i": 2, "--dx": "0.8px" })} cx="14.4" cy="-4" r="1" fill="#ffffff"/>
    </g>
  </>
);

const NEWYEAR = (
  <>
    <Glow id="ring-paper" stops={[["0", "#fff6d6"], [".35", "#ffc27c"], [".7", "#f25a34"], ["1", "#b52a20"]]} />
    <circle r="11.7" fill="none" stroke="#d8363c" strokeWidth="2.2"/>
    <circle r="11.7" fill="none" stroke="#ff8a78" strokeWidth="0.79"/>
    <circle r="11.7" fill="none" stroke="#ffd98a" strokeWidth="0.9" strokeDasharray="1.1 5.03" strokeLinecap="round"/>
    <g>
      <g className="ring-lan">
        <path d="M9.2 7.4V8.6" stroke="#5a1a1c" strokeWidth="0.7"/>
        <rect x="7.9" y="8.4" width="2.6" height="0.8" rx="0.3" fill="#5a1a1c"/>
        <ellipse cx="9.2" cy="11.6" rx="2.9" ry="2.7" fill="#b3212b"/>
        <ellipse className="ring-lanlit" cx="9.2" cy="11.6" rx="2.9" ry="2.7" fill="url(#ring-paper)"/>
        <rect x="8" y="14" width="2.4" height="0.8" rx="0.3" fill="#5a1a1c"/>
      </g>
    </g>
  </>
);

const MARKET = (
  <>
    <Glow id="ring-bulb" stops={[["0", "#fffdf2"], [".35", "#ffe9a8"], [".8", "#ffc45c"], ["1", "#e89a34"]]} />
    <circle r="11.7" fill="none" stroke="#5a2440" strokeWidth="2.2"/>
    <g className="ring-tube">
      <g className="ring-seg" style={own({ "--d": "300ms" })}>
        <path d="M11.7 0A11.7 11.7 0 0 1 -0.12 11.7" fill="none" stroke="#ff4f9a" strokeWidth="2.2" strokeLinecap="butt"/>
        <path d="M11.7 0A11.7 11.7 0 0 1 -0.12 11.7" fill="none" stroke="#ffe0ee" strokeWidth="0.8" strokeLinecap="butt"/>
      </g>
      <g className="ring-seg" style={own({ "--d": "0ms" })}>
        <path d="M0 11.7A11.7 11.7 0 0 1 -11.7 -0.12" fill="none" stroke="#ff4f9a" strokeWidth="2.2" strokeLinecap="butt"/>
        <path d="M0 11.7A11.7 11.7 0 0 1 -11.7 -0.12" fill="none" stroke="#ffe0ee" strokeWidth="0.8" strokeLinecap="butt"/>
      </g>
      <g className="ring-seg" style={own({ "--d": "430ms" })}>
        <path d="M-11.7 0A11.7 11.7 0 0 1 0.12 -11.7" fill="none" stroke="#ff4f9a" strokeWidth="2.2" strokeLinecap="butt"/>
        <path d="M-11.7 0A11.7 11.7 0 0 1 0.12 -11.7" fill="none" stroke="#ffe0ee" strokeWidth="0.8" strokeLinecap="butt"/>
      </g>
      <g className="ring-seg" style={own({ "--d": "150ms" })}>
        <path d="M0 -11.7A11.7 11.7 0 0 1 11.7 0.12" fill="none" stroke="#ff4f9a" strokeWidth="2.2" strokeLinecap="butt"/>
        <path d="M0 -11.7A11.7 11.7 0 0 1 11.7 0.12" fill="none" stroke="#ffe0ee" strokeWidth="0.8" strokeLinecap="butt"/>
      </g>
    </g>
    <g>
      <g>
        <circle cx="-11.06" cy="-5.16" r="0.75" fill="#2a2228"/>
        <circle cx="-12.24" cy="-5.71" r="1.75" fill="#7a6a5a"/>
        <circle className="ring-sl" style={own({ "--i": 0 })} cx="-12.24" cy="-5.71" r="1.75" fill="url(#ring-bulb)"/>
      </g>
      <g>
        <circle cx="-6.64" cy="-10.23" r="0.75" fill="#2a2228"/>
        <circle cx="-7.35" cy="-11.32" r="1.75" fill="#7a6a5a"/>
        <circle className="ring-sl" style={own({ "--i": 1 })} cx="-7.35" cy="-11.32" r="1.75" fill="url(#ring-bulb)"/>
      </g>
      <g>
        <circle cx="0" cy="-12.2" r="0.75" fill="#2a2228"/>
        <circle cx="0" cy="-13.5" r="1.75" fill="#7a6a5a"/>
        <circle className="ring-sl" style={own({ "--i": 2 })} cx="0" cy="-13.5" r="1.75" fill="url(#ring-bulb)"/>
      </g>
      <g>
        <circle cx="6.64" cy="-10.23" r="0.75" fill="#2a2228"/>
        <circle cx="7.35" cy="-11.32" r="1.75" fill="#7a6a5a"/>
        <circle className="ring-sl" style={own({ "--i": 3 })} cx="7.35" cy="-11.32" r="1.75" fill="url(#ring-bulb)"/>
      </g>
      <g>
        <circle cx="11.06" cy="-5.16" r="0.75" fill="#2a2228"/>
        <circle cx="12.24" cy="-5.71" r="1.75" fill="#7a6a5a"/>
        <circle className="ring-sl" style={own({ "--i": 4 })} cx="12.24" cy="-5.71" r="1.75" fill="url(#ring-bulb)"/>
      </g>
      <g className="ring-cup">
        <path d="M9.9 6.2L12.3 0.9" stroke="#ffe0ee" strokeWidth="1.2" strokeLinecap="round"/>
        <path d="M10.5 4.9L11.2 3.3" stroke="#ff4f9a" strokeWidth="1.2"/>
        <path d="M5.7 6.6H12.3L11.4 13Q9 14 6.6 13Z" fill="#f3dcb8"/>
        <path d="M6.3 10.6H11.7L11.4 13Q9 14 6.6 13Z" fill="#d9a878"/>
        <circle cx="7.6" cy="12.1" r="0.8" fill="#3a2620"/>
        <circle cx="9.2" cy="12.5" r="0.8" fill="#3a2620"/>
        <circle cx="10.6" cy="11.9" r="0.8" fill="#3a2620"/>
        <rect x="5.3" y="5.6" width="7.4" height="1.3" rx="0.6" fill="#ff8fbd"/>
        <path d="M6.6 7.6L6.9 10" stroke="#ffffff" strokeOpacity=".7" strokeWidth="0.6" strokeLinecap="round"/>
      </g>
    </g>
  </>
);

const KOI = (
  <>
    <circle r="11.7" fill="none" stroke="#5fa27e" strokeWidth="2.3"/>
    <path d="M-11.44 -3.28A11.9 11.9 0 0 1 5.95 -10.31" fill="none" stroke="#c4ead2" strokeWidth="0.8" strokeLinecap="round"/>
    <path d="M10.9 3.97A11.6 11.6 0 0 1 -5.8 10.05" fill="none" stroke="#3f7a5c" strokeWidth="0.8" strokeLinecap="round"/>
    <g>
      <circle cx="-10.57" cy="6.1" r="3" fill="#3f8f5a" stroke="#2c6b44" strokeWidth="0.5"/>
      <path d="M-10.57 6.1l-2.7 -1.35" stroke="#2c6b44" strokeWidth="0.5"/>
      <g className="ring-lilyf">
        <ellipse cx="-10.57" cy="4.6" rx="1" ry="1.7" fill="#f6a8c8" transform="rotate(0 -10.57 6.1)"/>
        <ellipse cx="-10.57" cy="4.6" rx="1" ry="1.7" fill="#f6a8c8" transform="rotate(72 -10.57 6.1)"/>
        <ellipse cx="-10.57" cy="4.6" rx="1" ry="1.7" fill="#f6a8c8" transform="rotate(144 -10.57 6.1)"/>
        <ellipse cx="-10.57" cy="4.6" rx="1" ry="1.7" fill="#f6a8c8" transform="rotate(216 -10.57 6.1)"/>
        <ellipse cx="-10.57" cy="4.6" rx="1" ry="1.7" fill="#f6a8c8" transform="rotate(288 -10.57 6.1)"/>
        <circle cx="-10.57" cy="6.1" r="0.9" fill="#ffe9a0"/>
      </g>
    </g>
    <g className="ring-koi">
      <g className="ring-wake">
        <path d="M13.47 -1.89A13.6 13.6 0 0 1 13.53 1.42" fill="none" stroke="#d4f1f0" strokeWidth="0.6" strokeLinecap="round"/>
        <path d="M10.18 -0.71A10.2 10.2 0 0 1 10.16 0.89" fill="none" stroke="#d4f1f0" strokeWidth="0.5" strokeLinecap="round"/>
      </g>
      <path className="ring-tail" style={own({ transformOrigin: "10.51px 5.59px" })} d="M10.51 5.59L14.14 2.75L11.25 3.87L9.39 2Z" fill="#ffc9a0" stroke="#f2622a" strokeWidth="0.35" strokeLinejoin="round"/>
      <path d="M2.83 13.49L6.38 14.34L5.23 12.64Z" fill="#ffd9bd"/>
      <path d="M2.06 9.8L3.3 7.41L3.87 9.35Z" fill="#ffd9bd"/>
      <path d="M10.99 5.84L10.52 7.18L9.87 8.48L9.05 9.71L8.06 10.83L6.92 11.82L5.63 12.65L4.23 13.29L2.75 13.72L1.22 13.92L-0.32 13.78L-1.78 13.23L-2.88 11.55L-2.88 11.55L-1.39 10.35L-0.23 10.02L0.86 9.79L1.93 9.61L2.99 9.39L4.05 9.09L5.1 8.72L6.15 8.26L7.18 7.7L8.18 7.03L9.14 6.24L10.02 5.33Z" fill="#fff7ee"/>
      <path d="M9.56 8.98L9.38 9.25L9.19 9.52L9 9.78L8.79 10.03L8.58 10.28L8.36 10.53L8.13 10.77L7.89 11L7.65 11.22L7.39 11.44L7.13 11.65L6.87 11.86L5.06 8.74L5.29 8.64L5.52 8.55L5.75 8.45L5.98 8.34L6.21 8.23L6.44 8.11L6.67 7.99L6.89 7.87L7.12 7.74L7.34 7.6L7.56 7.46L7.79 7.31Z" fill="#f2622a"/>
      <path d="M5.31 12.82L5.17 12.89L5.03 12.96L4.89 13.02L4.75 13.08L4.61 13.14L4.46 13.2L4.32 13.26L4.17 13.31L4.03 13.36L3.88 13.41L3.74 13.46L3.59 13.51L3.11 11.7L3.24 11.67L3.37 11.63L3.49 11.59L3.62 11.55L3.75 11.51L3.88 11.47L4 11.42L4.13 11.38L4.25 11.33L4.38 11.28L4.5 11.23L4.63 11.18Z" fill="#f2622a"/>
      <path d="M0.29 13.88L0.03 13.84L-0.23 13.8L-0.49 13.74L-0.74 13.67L-0.99 13.59L-1.24 13.5L-1.49 13.39L-1.73 13.26L-1.96 13.12L-2.18 12.96L-2.4 12.77L-2.6 12.55L-2.36 11.38L-2.14 11.37L-1.92 11.37L-1.7 11.36L-1.48 11.36L-1.26 11.36L-1.05 11.36L-0.83 11.35L-0.62 11.35L-0.4 11.34L-0.19 11.33L0.02 11.32L0.24 11.3Z" fill="#f2622a"/>
      <circle cx="-1.4" cy="12.53" r="0.42" fill="#2a2320"/>
      <circle cx="-1.25" cy="11.13" r="0.42" fill="#2a2320"/>
    </g>
  </>
);

const TEAHOUSE = (
  <>
    <Glow id="ring-tea" stops={[["0", "#ffe6a8"], [".6", "#ffb347"], ["1", "#e7741f"]]} />
    <circle r="11.7" fill="none" stroke="#6fae9b" strokeWidth="2.2"/>
    <circle r="11.7" fill="none" stroke="#a9d8c6" strokeWidth="1.5"/>
    <path d="M-10.9 -4.3A11.7 11.7 0 0 1 -1.2 -11.64" fill="none" stroke="#f1fbf6" strokeWidth="0.8" strokeLinecap="round"/>
    <path d="M4.4 -11.8l.6 1.5M9.2 -8.2l-1.3 1.2l.4 .9M-11.2 4.4l1.6 -.5M-6.4 10.6l.9 -1.6l-.6 -.6M-1 12.3l.3 -1.7" fill="none" stroke="#4f8f7c" strokeWidth="0.35" strokeLinecap="round" opacity="0.8"/>
    <circle className="ring-glaze" r="11.7" fill="none" stroke="#ffcf86" strokeWidth="1.3" strokeLinecap="round" pathLength="100" strokeDasharray="16 84"/>
    <g fill="none" stroke="#ffffff" strokeLinecap="round" strokeWidth="0.8">
      <path className="ring-steam" style={own({ "--i": 0 })} d="M12.4 7.2q1.9 -1.5 .8 -3.1t1 -3.1"/>
      <path className="ring-steam" style={own({ "--i": 1 })} d="M15 8.6q1.5 -1.2 .7 -2.5t.7 -2.4"/>
    </g>
    <g className="ring-pot">
      <path d="M12.4 9.4q3 -.2 2.6 2.4q-.3 1.6 -2.4 1.6" fill="none" stroke="#8f3a2b" strokeWidth="1.1" strokeLinecap="round"/>
      <path d="M7.2 11.6q-1.8 -.4 -2.6 -2.6l.9 -.5q1.2 1.4 2.4 1.7Z" fill="#b5523a"/>
      <ellipse cx="10" cy="11.3" rx="3.7" ry="3.1" fill="#b5523a"/>
      <ellipse className="ring-potlit" cx="10" cy="11.3" rx="3.7" ry="3.1" fill="url(#ring-tea)"/>
      <path d="M7.8 8.9q2.2 -1.3 4.4 0" fill="none" stroke="#6e261e" strokeWidth="0.5"/>
      <ellipse cx="10" cy="8" rx="1" ry="0.8" fill="#d86a48"/>
      <ellipse cx="8.8" cy="10.3" rx="0.8" ry="1.2" transform="rotate(25 8.8 10.3)" fill="#fff" opacity="0.45"/>
    </g>
  </>
);

/** One loaded stroke of the brush round the picture, heavy where it lands and running dry before it closes, in the pieces it is drawn by. */
function enso(pieces: number): string[] {
  const steps = 72;
  const at = (n: number): readonly [outer: string, inner: string] => {
    const u = n / steps;
    const angle = ((128 + 336 * u) * Math.PI) / 180;
    const half = (u < 0.05 ? 1.2 + 30 * u : 2.7 - 2.2 * Math.pow((u - 0.05) / 0.95, 0.8)) / 2;
    const r = 11.8 + 0.3 * Math.sin(u * 9) + 0.2 * Math.sin(u * 23 + 1);
    const point = (far: number) => `${(far * Math.cos(angle)).toFixed(2)} ${(far * Math.sin(angle)).toFixed(2)}`;
    return [point(r + half), point(r - half)];
  };
  const each = steps / pieces;
  // each runs a step into the next, so no seam shows between them
  return Array.from({ length: pieces }, (_, k) => {
    const edge = Array.from({ length: Math.min(each + 2, steps - k * each + 1) }, (_n, n) => at(k * each + n));
    return `M${[...edge.map(([outer]) => outer), ...edge.map(([, inner]) => inner).reverse()].join("L")}Z`;
  });
}

const INKWASH = (
  <>
    <circle r="11.8" fill="none" stroke="#efe9da" strokeWidth="3.6"/>
    <circle r="13.6" fill="none" stroke="#000000" strokeOpacity=".25" strokeWidth="0.5"/>
    {enso(8).map((d, n) => <path key={d} className="ring-ink" style={own({ "--i": n })} d={d} fill="#16171a"/>)}
    <path d="M6 10.39A12 12 0 0 0 11.28 4.1M10.63 -4.96A11.5 11.5 0 0 0 5.75 -9.96" fill="none" stroke="#efe9da" strokeOpacity=".45" strokeWidth="0.4"/>
    <g transform="translate(9.8 10.4) rotate(7)">
      <g className="ring-stamp">
        <rect x="-3" y="-3" width="6" height="6" rx="0.9" fill="#d2481e" stroke="#efe9da" strokeWidth="0.6"/>
        <path d="M-1.3 -1.1H1.3M0 -1.1V1.4M-1.4 1.4H1.4M-1.2 0.2H1.2" stroke="#fbe9dc" strokeWidth="0.55" strokeLinecap="round"/>
      </g>
    </g>
  </>
);

/** By board; a board with no ring, or one this build does not know, has none. */
const RINGS: ReadonlyMap<string, ReactNode> = new Map([["parlour", WINTER], ["newyear", NEWYEAR], ["market", MARKET], ["koi", KOI], ["teahouse", TEAHOUSE], ["moon", MOON_RING], ["inkwash", INKWASH]]);

/** The ring of `board` round a picture `size` px across, playing `act` as it is drawn. */
export function RingArt({ board, size, act }: { board: string; size: number; act: "sit" | "win" | "rest" }) {
  const art = RINGS.get(board);
  const side = (size * 40) / 22;
  return art === undefined ? null : (
    <svg className={`ring ring-${act}`} data-ring={board} viewBox="-20 -20 40 40" width={side} height={side} aria-hidden="true">{art}</svg>
  );
}
