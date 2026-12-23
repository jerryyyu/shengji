// The gift's picture: a box in the snow with a night sky over it, the board
// it holds and a snow globe. Each part is a picture of its own, so the opening
// moves them apart (opening.ts). The scene is SIZE square; the sky and the slow
// flakes reach SKY above it, where the letter lies.

export const SIZE = 320;
const SKY = 150;
/** Left, top, width, height. */
type Box = readonly [number, number, number, number];
type Point = readonly [number, number];
export interface Part {
  id: string;
  box: Box;
  svg: string;
  /** The half of the box it is part of, and moves with. */
  of?: "back" | "front";
  /** What it turns and grows about; its middle when absent. */
  about?: Point;
  /** Not seen until the opening. */
  hidden?: true;
}

/** The colours, by the name a shape paints with. */
const PAINT: Readonly<Record<string, string>> = {
  gf: `<linearGradient id="gf" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#3b8259"/><stop offset=".5" stop-color="#28603f"/><stop offset="1" stop-color="#173a29"/></linearGradient>`,
  gs: `<linearGradient id="gs" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#1e4a34"/><stop offset="1" stop-color="#0e2419"/></linearGradient>`,
  gt: `<linearGradient id="gt" x1="0" y1="1" x2="1" y2="0"><stop offset="0" stop-color="#4c9a6c"/><stop offset=".55" stop-color="#37795a"/><stop offset="1" stop-color="#27583f"/></linearGradient>`,
  lf: `<linearGradient id="lf" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#44906a"/><stop offset="1" stop-color="#1f4c35"/></linearGradient>`,
  sh: `<linearGradient id="sh" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#03100a" stop-opacity=".62"/><stop offset="1" stop-color="#03100a" stop-opacity="0"/></linearGradient>`,
  cool: `<linearGradient id="cool" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#8fb0ee" stop-opacity="0"/><stop offset="1" stop-color="#8fb0ee" stop-opacity=".3"/></linearGradient>`,
  rb: `<linearGradient id="rb" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#b98634"/><stop offset=".22" stop-color="#fbeec6"/><stop offset=".5" stop-color="#e8c066"/><stop offset=".85" stop-color="#c9973f"/><stop offset="1" stop-color="#96692a"/></linearGradient>`,
  rbd: `<linearGradient id="rbd" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#c79a45"/><stop offset="1" stop-color="#85591f"/></linearGradient>`,
  rbt: `<linearGradient id="rbt" x1="0" y1="1" x2="1" y2="0"><stop offset="0" stop-color="#f3d58a"/><stop offset=".5" stop-color="#fdf2cf"/><stop offset="1" stop-color="#d9ac52"/></linearGradient>`,
  lp: `<linearGradient id="lp" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#fdf3d2"/><stop offset=".45" stop-color="#e9c36a"/><stop offset="1" stop-color="#a8782c"/></linearGradient>`,
  lpr: `<linearGradient id="lpr" x1="1" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#f1d58e"/><stop offset=".5" stop-color="#d7a94e"/><stop offset="1" stop-color="#8f6424"/></linearGradient>`,
  hole: `<linearGradient id="hole" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#6b4a18"/><stop offset="1" stop-color="#a47a30"/></linearGradient>`,
  snow: `<linearGradient id="snow" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#f3f7fd"/><stop offset=".5" stop-color="#cdd9ee"/><stop offset="1" stop-color="#93a7cf"/></linearGradient>`,
  dsn: `<linearGradient id="dsn" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#f6f9fe"/><stop offset=".5" stop-color="#e3ebf8"/><stop offset="1" stop-color="#d3def2" stop-opacity="0"/></linearGradient>`,
  gsn: `<linearGradient id="gsn" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#d5e0f3"/><stop offset=".35" stop-color="#9fb2d8"/><stop offset="1" stop-color="#5b6fa6"/></linearGradient>`,
  gsn2: `<linearGradient id="gsn2" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#eef3fb"/><stop offset=".4" stop-color="#b9c8e6"/><stop offset="1" stop-color="#6f84b8"/></linearGradient>`,
  sky: `<radialGradient id="sky" gradientUnits="userSpaceOnUse" cx="122" cy="230" r="300"><stop offset="0" stop-color="#31468a"/><stop offset=".45" stop-color="#1a2757"/><stop offset="1" stop-color="#0a0f2a"/></radialGradient>`,
  halo: `<radialGradient id="halo"><stop offset="0" stop-color="#ffe2a0" stop-opacity=".85"/><stop offset=".35" stop-color="#ffc56a" stop-opacity=".3"/><stop offset="1" stop-color="#ffb85a" stop-opacity="0"/></radialGradient>`,
  warm: `<radialGradient id="warm"><stop offset="0" stop-color="#fff1c9" stop-opacity=".95"/><stop offset=".3" stop-color="#ffcf7c" stop-opacity=".55"/><stop offset="1" stop-color="#ff9f3e" stop-opacity="0"/></radialGradient>`,
  mouth: `<radialGradient id="mouth" cx=".5" cy=".62" r=".6"><stop offset="0" stop-color="#ffe7a8"/><stop offset=".5" stop-color="#c98a37"/><stop offset="1" stop-color="#3a2710"/></radialGradient>`,
  cast: `<radialGradient id="cast"><stop offset="0" stop-color="#0c1640" stop-opacity=".7"/><stop offset=".6" stop-color="#0c1640" stop-opacity=".3"/><stop offset="1" stop-color="#0c1640" stop-opacity="0"/></radialGradient>`,
  fk: `<radialGradient id="fk"><stop offset="0" stop-color="#fff" stop-opacity=".95"/><stop offset=".45" stop-color="#f1f5fd" stop-opacity=".7"/><stop offset="1" stop-color="#e6eefc" stop-opacity="0"/></radialGradient>`,
  gl: `<radialGradient id="gl" cx=".36" cy=".3" r=".75"><stop offset="0" stop-color="#eaf1ff" stop-opacity=".5"/><stop offset=".55" stop-color="#9db4e6" stop-opacity=".2"/><stop offset="1" stop-color="#6f8fd6" stop-opacity=".34"/></radialGradient>`,
  gbase: `<linearGradient id="gbase" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#3f8a60"/><stop offset=".45" stop-color="#2b6646"/><stop offset="1" stop-color="#153626"/></linearGradient>`,
  puff: `<radialGradient id="puff"><stop offset="0" stop-color="#ffffff" stop-opacity=".95"/><stop offset=".5" stop-color="#e6eefc" stop-opacity=".55"/><stop offset="1" stop-color="#dbe6fa" stop-opacity="0"/></radialGradient>`,
  pf: `<pattern id="pf" width="26" height="24" patternUnits="userSpaceOnUse" patternTransform="matrix(1 .113 0 1 0 0)"><g stroke="#8fd0a6" stroke-opacity=".22" stroke-width="1" stroke-linecap="round"><path d="M7 4v8M3.5 6l7 4M10.5 6l-7 4"/><path d="M20 15v6M17.4 16.5l5.2 3M22.6 16.5l-5.2 3"/></g><circle cx="19" cy="5" r="1" fill="#f3d58a" fill-opacity=".3"/></pattern>`,
  ps: `<pattern id="ps" width="14" height="24" patternUnits="userSpaceOnUse" patternTransform="matrix(1 -.269 0 1 0 0)"><g stroke="#8fd0a6" stroke-opacity=".13" stroke-width="1" stroke-linecap="round"><path d="M4 4v8M2 6l4 4M6 6l-4 4"/><path d="M10.5 15v6M9 16.5l3 3M12 16.5l-3 3"/></g></pattern>`,
};

/** A pine standing at (x, y), `h` tall, its shaded and its lit side, with snow on its boughs. */
function pine([x, y]: Point, h: number, [tone, lit]: readonly [string, string]): string {
  const w = h * 0.52;
  return [0, 1, 2].map((n) => {
    const t = y - h + n * h * 0.24;
    const ww = w * (0.5 + n * 0.25);
    const b = t + h * 0.46;
    return `<path d="M${x - 0.6} ${t}L${x + ww * 0.52} ${b}Q${x} ${b + 3} ${x - ww * 0.5} ${b - 1}Z" fill="${tone}"/>`
      + `<path d="M${x - 0.6} ${t}L${x - ww * 0.5} ${b - 1}Q${x - ww * 0.2} ${b - 3} ${x - 1.5} ${t + h * 0.2}Z" fill="${lit}" fill-opacity=".55"/>`
      + `<path d="M${x - 0.6} ${t}L${x + ww * 0.16} ${t + h * 0.13}Q${x - 1} ${t + h * 0.1} ${x - ww * 0.2} ${t + h * 0.16}Z" fill="#dfe8f8" fill-opacity=".8"/>`;
  }).join("");
}
const bulb = (x: number, y: number, colour: string, r: number) => `<circle cx="${x}" cy="${y}" r="${r * 5}" fill="url(#halo)"/>`
  + `<circle cx="${x}" cy="${y}" r="${r}" fill="${colour}"/><circle cx="${x - r * 0.3}" cy="${y - r * 0.35}" r="${r * 0.4}" fill="#fff" fill-opacity=".8"/>`;

/** The same numbers every time. */
function dice(seed: number): () => number {
  let n = seed;
  return () => { n = (n * 1_664_525 + 1_013_904_223) >>> 0; return n / 4_294_967_296; };
}
/** `count` flakes, a fifth of them big and soft, each where `place` says. */
function flakes([seed, count]: Point, least: number, place: (rnd: () => number) => Point): string {
  const rnd = dice(seed);
  return Array.from({ length: count }, () => {
    const big = rnd() < 0.2;
    const r = big ? 2.4 + rnd() * 1.8 : least + rnd() * 1.2;
    const [x, y] = place(rnd).map((v) => v.toFixed(1));
    return big ? `<circle cx="${x}" cy="${y}" r="${(r * 1.5).toFixed(1)}" fill="url(#fk)"/>`
      : `<circle cx="${x}" cy="${y}" r="${r.toFixed(1)}" fill="#fff" fill-opacity="${(0.6 + rnd() * 0.35).toFixed(2)}"/>`;
  }).join("");
}
/** The snow the box throws up: a fan about its mouth, `far` across. */
const fan = (far: number) => (rnd: () => number): Point => {
  const [a, d] = [-Math.PI / 2 + (rnd() - 0.5) * 3.7, far * (0.25 + 0.75 * Math.sqrt(rnd()))];
  return [163 + Math.cos(a) * d, 170 + Math.sin(a) * d];
};
const overSky = (rnd: () => number): Point => [14 + rnd() * 292, -140 + rnd() * 330];
/** Each picture of thrown snow: its seed, how many flakes, how far they reach. */
const THROWN = [[11, 16, 100], [23, 15, 112], [37, 14, 92], [51, 13, 118], [67, 13, 106], [83, 13, 122]] as const;
const SLOW = [[71, 7], [89, 6]] as const;

/** Every part, the farthest first. The board lies between the two halves of the box. */
export const PARTS: readonly Part[] = [
  { id: "bg", box: [0, -150, 320, 470], svg: `<rect y="-150" width="320" height="470" fill="url(#sky)"/>
    <g fill="#dfe8fb"><circle cx="38" cy="-112" r="1" opacity=".5"/><circle cx="96" cy="-64" r=".8" opacity=".4"/><circle cx="188" cy="-128" r="1.2" opacity=".55"/><circle cx="270" cy="-86" r=".9" opacity=".45"/><circle cx="148" cy="-22" r=".8" opacity=".4"/><circle cx="300" cy="-30" r="1.1" opacity=".5"/><circle cx="22" cy="-18" r=".9" opacity=".4"/></g>
    <g fill="#dfe8fb"><circle cx="212" cy="38" r="1.1" opacity=".7"/><circle cx="262" cy="74" r=".9" opacity=".5"/><circle cx="286" cy="26" r="1.3" opacity=".6"/><circle cx="236" cy="112" r=".8" opacity=".4"/><circle cx="26" cy="118" r="1" opacity=".45"/><circle cx="64" cy="150" r=".8" opacity=".4"/><circle cx="300" cy="136" r="1" opacity=".5"/></g>
    <path d="M0 236C46 222 96 232 150 228C212 224 262 214 320 228V320H0Z" fill="url(#gsn)"/>
    ${pine([34, 236], 86, ["#143a34", "#2c6a55"])}${pine([70, 232], 52, ["#12332f", "#285e4d"])}${pine([287, 228], 70, ["#133732", "#2a6451"])}
    <path d="M0 262C52 248 112 262 178 258C240 254 284 262 320 254V320H0Z" fill="url(#gsn2)"/>
    <ellipse cx="214" cy="266" rx="92" ry="13" fill="url(#cast)"/>
    <path d="M-6 50C22 86 66 96 104 80C132 68 150 58 176 62C214 68 232 92 268 88C292 85 310 68 326 46" fill="none" stroke="#173d2c" stroke-width="3.2" stroke-linecap="round"/>
    <path d="M-6 50C22 86 66 96 104 80C132 68 150 58 176 62C214 68 232 92 268 88C292 85 310 68 326 46" fill="none" stroke="#3d8560" stroke-width="1.2" stroke-dasharray="2 5" stroke-linecap="round"/>
    ${bulb(12, 71, "#ffd98a", 3.1)}${bulb(44, 89, "#ffb866", 2.7)}${bulb(84, 88, "#fff0c4", 3.3)}${bulb(126, 70, "#ffc978", 2.6)}${bulb(218, 77, "#ffdf9a", 2.8)}${bulb(254, 90, "#ffb866", 3.2)}${bulb(298, 76, "#fff0c4", 2.9)}` },
  { id: "glow", box: [23, 30, 280, 280], svg: `<circle cx="163" cy="170" r="140" fill="url(#warm)"/>`, about: [163, 170], hidden: true },
  { id: "inner", of: "back", box: [80, 148, 166, 34], svg: `<path d="M84 166L190 178L242 164L136 152Z" fill="url(#mouth)"/><path d="M84 166L136 152L242 164" fill="none" stroke="#1c4632" stroke-width="2.4"/>` },
  { id: "body", of: "front", box: [78, 158, 170, 114], svg: `<path d="M84 166L190 178V266L84 248Z" fill="url(#gf)"/><path d="M190 178L242 164V246L190 266Z" fill="url(#gs)"/>
    <path d="M84 166L190 178V266L84 248Z" fill="url(#pf)"/><path d="M190 178L242 164V246L190 266Z" fill="url(#ps)"/>
    <path d="M84 166L190 178V202L84 190Z" fill="url(#sh)"/><path d="M190 178L242 164V188L190 202Z" fill="url(#sh)"/>
    <path d="M84 214L190 230V266L84 248Z" fill="url(#cool)"/><path d="M190 230L242 212V246L190 266Z" fill="url(#cool)" opacity=".6"/>
    <path d="M190 179V265.5" stroke="#bfe6cf" stroke-opacity=".26" stroke-width="1.1"/><path d="M84.5 167V247.5" stroke="#bfe6cf" stroke-opacity=".3" stroke-width="1"/>` },
  { id: "bands", of: "front", box: [120, 164, 110, 100], svg: `<path d="M145 172.9L150 173.5V259.3L145 258.4Z" fill="#06140d" fill-opacity=".3"/>
    <path d="M126.5 170.8L145 172.9V258.4L126.5 255.2Z" fill="url(#rb)"/><path d="M126.5 170.8L145 172.9V188L126.5 186Z" fill="#5c3c10" fill-opacity=".45"/>
    <path d="M213 171.8L223.5 169V253.1L213 257.1Z" fill="url(#rbd)"/><path d="M213 171.8L223.5 169V184L213 187Z" fill="#3a2508" fill-opacity=".5"/><path d="M214.2 172V256.4" stroke="#f3d58a" stroke-opacity=".5" stroke-width=".9"/>` },
  { id: "drift", box: [50, 240, 240, 44], svg: `<path d="M56 266C74 250 96 262 120 258C146 253 168 270 196 267C216 265 238 249 264 258C278 263 284 272 276 280H58C52 276 52 270 56 266Z" fill="url(#dsn)"/>
    <path d="M70 262C84 256 98 263 118 261" fill="none" stroke="#fff" stroke-opacity=".7" stroke-width="1.4" stroke-linecap="round"/>` },
  { id: "lid", of: "front", box: [70, 118, 186, 72], about: [163, 160], svg: `<path d="M78 144L191 157V181L78 168Z" fill="url(#lf)"/><path d="M191 157L248 142V166L191 181Z" fill="url(#gs)"/>
    <path d="M78 144L191 157V181L78 168Z" fill="url(#pf)"/><path d="M78 144L191 157L248 142L135 129Z" fill="url(#gt)"/>
    <path d="M125.5 149.5L143.5 151.5L200.5 136.5L182.5 134.5Z" fill="url(#rbt)"/><path d="M100.8 138L112.2 135L225.2 148L213.8 151Z" fill="url(#rbt)"/>
    <path d="M125.5 149.5L143.5 151.5V175.5L125.5 173.5Z" fill="url(#rb)"/><path d="M213.8 151L225.2 148V172L213.8 175Z" fill="url(#rbd)"/>
    <path d="M143.5 151.5L148 152V176L143.5 175.5Z" fill="#06140d" fill-opacity=".28"/>
    <path d="M78 144L191 157" stroke="#d6f2df" stroke-opacity=".55" stroke-width="1.2"/><path d="M191 157L248 142" stroke="#d6f2df" stroke-opacity=".22" stroke-width="1"/><path d="M191 157.5V180.5" stroke="#bfe6cf" stroke-opacity=".3" stroke-width="1"/>
    <path d="M76 147C79 137 94 130 110 131C121 132 124 137 118 141C112 145 104 144 99 149C95 154 91 151 88 156C84 160 76 157 76 147Z" fill="url(#snow)"/>
    <path d="M82 141C88 136 98 134 108 134.5" fill="none" stroke="#fff" stroke-opacity=".85" stroke-width="1.3" stroke-linecap="round"/>
    <path d="M214 136C220 133 232 134 240 138C245 141 240 144 233 143C226 142 218 142 214 139Z" fill="url(#snow)"/>` },
  { id: "sprig", of: "front", box: [120, 112, 60, 44], about: [160, 142], svg: `<g fill="none" stroke-linecap="round"><path d="M160 142C150 134 140 128 127 124" stroke="#1d4a36" stroke-width="2"/>
    <g stroke="#3f8c63" stroke-width="1.5"><path d="M152 136l-2-8M146 132l-1-9M140 129l1-8M134 126l2-7M150 136l-9 2M144 132l-9 3M138 129l-8 4M132 126l-6 4"/></g>
    <g stroke="#7cc09a" stroke-width=".9" stroke-opacity=".8"><path d="M146 132l-1-9M134 126l2-7M144 132l-9 3"/></g></g>
    <circle cx="151" cy="143" r="3.6" fill="#b3414c"/><circle cx="150" cy="142" r="1.2" fill="#f2b9b4" fill-opacity=".8"/><circle cx="145.5" cy="146.5" r="3" fill="#8f2f3c"/><circle cx="144.8" cy="145.8" r="1" fill="#f2b9b4" fill-opacity=".6"/>` },
  { id: "tailL", of: "front", box: [120, 136, 52, 68], about: [162, 142], svg: `<path d="M160 142C150 150 140 158 132 172C128 180 126 189 128 198L137 191L142 200C142 188 146 174 154 162C158 155 163 148 166 143Z" fill="url(#lp)"/>
    <path d="M157 146C148 154 140 163 135 175" fill="none" stroke="#fff8e0" stroke-opacity=".7" stroke-width="1.3" stroke-linecap="round"/><path d="M150 166C146 174 143 184 142 196" fill="none" stroke="#7d5519" stroke-opacity=".5" stroke-width="1.2"/>` },
  { id: "tailR", of: "front", box: [156, 136, 58, 58], about: [164, 142], svg: `<path d="M165 141C177 145 191 152 201 164C206 171 208 179 207 186L199 181L196 190C195 179 190 169 182 161C175 154 168 149 162 145Z" fill="url(#lpr)"/>
    <path d="M170 145C180 150 190 157 197 167" fill="none" stroke="#fff3cf" stroke-opacity=".5" stroke-width="1.1" stroke-linecap="round"/>` },
  { id: "loopL", of: "front", box: [92, 100, 78, 50], about: [163, 141], svg: `<path d="M163 141C150 127 128 106 111 110C96 114 98 134 115 140C131 146 150 144 163 141Z" fill="url(#lp)"/>
    <path d="M155 137C145 127 130 117 119 119C111 121 112 131 123 134.5C134 138 147 138.5 155 137Z" fill="url(#hole)"/>
    <path d="M152 129C141 119 126 110 113 113C106 115 103 121 105 127" fill="none" stroke="#fffbe9" stroke-opacity=".85" stroke-width="1.6" stroke-linecap="round"/>
    <path d="M112 138C126 144 146 144 160 141.5" fill="none" stroke="#7d5519" stroke-opacity=".55" stroke-width="1.2"/>` },
  { id: "loopR", of: "front", box: [158, 98, 62, 50], about: [163, 141], svg: `<path d="M163 141C169 123 186 102 203 108C216 113 213 130 200 136C187 141 173 141.5 163 141Z" fill="url(#lpr)"/>
    <path d="M171 136C176 125 189 114 199 117C206 120 203 128 195 131C187 134 178 136 171 136Z" fill="url(#hole)"/>
    <path d="M170 130C176 119 188 108 199 110" fill="none" stroke="#fff6da" stroke-opacity=".7" stroke-width="1.4" stroke-linecap="round"/>` },
  { id: "knot", of: "front", box: [150, 130, 28, 24], about: [163, 141], svg: `<path d="M154 138C156 133 167 131 172 135C176 139 174 147 168 149C161 151 153 146 154 138Z" fill="url(#lp)"/>
    <path d="M158 136C161 134 166 134 169 136" fill="none" stroke="#fffbe9" stroke-opacity=".9" stroke-width="1.4" stroke-linecap="round"/><path d="M157 145C161 148 167 148 171 144" fill="none" stroke="#7d5519" stroke-opacity=".6" stroke-width="1.1"/>` },
  { id: "puff", box: [3, 10, 320, 320], svg: `<circle cx="163" cy="170" r="160" fill="url(#puff)"/>`, about: [163, 170], hidden: true },
  { id: "globe", box: [240, 106, 60, 68], about: [270, 164], hidden: true, svg: `<g transform="translate(245 108)"><ellipse cx="27" cy="59.5" rx="22" ry="4" fill="url(#cast)"/>
    <path d="M10.5 58.5L14.5 45.5H35.5L39.5 58.5Z" fill="url(#gbase)"/><path d="M14.5 45.5H35.5L36.4 48.4H13.6Z" fill="#e2b95c"/><path d="M14.5 45.5H24L23.4 48.4H13.6Z" fill="#fbeec6"/><path d="M12 53.4H38" stroke="#bfe6cf" stroke-opacity=".25" stroke-width=".8"/>
    <circle cx="25" cy="25" r="22" fill="#152352" fill-opacity=".5"/><circle cx="25" cy="25" r="22" fill="url(#gl)"/>
    <path d="M4.6 33C12 27.6 20 31 28 29.2C35 27.6 41 30 45.4 33A22 22 0 0 1 4.6 33Z" fill="url(#snow)"/>
    <rect x="23.8" y="29" width="2.6" height="4.6" fill="#5b3d22"/>
    <path d="M25 8.5L32.6 20.4Q25 22.6 17.4 20.4Z" fill="#2f7350"/><path d="M25 15L35.4 29.2Q25 32 14.6 29.2Z" fill="#28654a"/>
    <path d="M25 8.5L25 22L17.4 20.4Z" fill="#4c9a6c" fill-opacity=".75"/><path d="M25 15V31.2L14.6 29.2Z" fill="#4c9a6c" fill-opacity=".6"/>
    <path d="M25 8.5L28.4 13.8Q25.6 12.6 24.4 14.4Q23 12.8 21.6 13.9Z" fill="#f3f7fd"/><path d="M19.6 21.2Q22.6 19.6 25 21.4Q28 19.8 30.6 21.2Q25 23 19.6 21.2Z" fill="#eaf0fb"/>
    <g fill="#fff"><circle cx="12" cy="20" r="1"/><circle cx="37" cy="17" r=".9"/><circle cx="33" cy="9" r=".7"/><circle cx="15" cy="11" r=".7"/><circle cx="39.5" cy="26" r=".8"/><circle cx="9.5" cy="28" r=".7"/></g>
    <circle cx="25" cy="25" r="22" fill="none" stroke="#eef3ff" stroke-opacity=".8" stroke-width="1.2"/>
    <path d="M8.2 18.4A18.2 18.2 0 0 1 18.6 8" fill="none" stroke="#fff" stroke-opacity=".9" stroke-width="1.7" stroke-linecap="round"/><path d="M39.6 35.6A18 18 0 0 1 35 40.2" fill="none" stroke="#fff" stroke-opacity=".5" stroke-width="1.1" stroke-linecap="round"/></g>` },
  ...THROWN.map(([seed, count, far], n): Part => ({ id: `thrown${n + 1}`, box: [43, 50, 240, 240], about: [163, 170], hidden: true, svg: flakes([seed, count], 1, fan(far)) })),
  ...SLOW.map((of, n): Part => ({ id: `slow${n + 1}`, box: [0, -SKY, SIZE, 400], hidden: true, svg: flakes(of, 0.7, overSky) })),
];

/** A part as a picture: its shapes, and only the colours they use. */
export function pictureOf({ box: [x, y, w, h], svg }: Pick<Part, "box" | "svg">): string {
  const paints = Object.entries(PAINT).filter(([id]) => svg.includes(`url(#${id})`)).map(([, p]) => p).join("");
  return `data:image/svg+xml;charset=utf-8,${encodeURIComponent(
    `<svg xmlns="http://www.w3.org/2000/svg" viewBox="${x} ${y} ${w} ${h}" width="${w * 3}" height="${h * 3}"><defs>${paints}</defs>${svg}</svg>`)}`;
}
