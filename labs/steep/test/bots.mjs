// Head to head: node test/bots.mjs <rounds> <teamA> <teamB>, each smart or deep.
import { Round, mulberry } from '../js/rules.js';
import { smart, deep, wantBid, pickBury, viewOf } from '../js/ai.js';
const [, , N = 40, A = 'deep', B = 'smart', ms = 120] = process.argv;
const rnd = mulberry(5);
let sum = [0, 0],
  w = 0,
  t = 0,
  k = 0;
for (let g = 0; g < N; g++)
  for (const flip of [0, 1]) {
    const seed = mulberry(g * 77 + 1),
      r = new Round(['2', '5', '7', '10', 'A'][g % 5], g % 4, seed);
    while (r.phase === 'deal') {
      const { seat } = r.deal();
      const b = wantBid(r, seat);
      if (b) r.makeBid(seat, b);
    }
    r.closeBids();
    r.bury(pickBury(r.hands[r.banker], r.o));
    while (r.phase === 'play') {
      const s = r.turn,
        kind = s % 2 === flip ? A : B;
      const t0 = performance.now();
      const p = kind === 'deep' ? deep(viewOf(r, s), s, r.o, +ms, rnd) : smart(r, s);
      if (kind === 'deep') {
        t += performance.now() - t0;
        k++;
      }
      r.play(s, p);
    }
    const aAtk = r.banker % 2 !== flip,
      lv = r.atk >= 80 ? 1 + Math.floor((r.atk - 80) / 40) : -(r.atk === 0 ? 3 : r.atk < 40 ? 2 : 1);
    sum[0] += aAtk ? r.atk : -r.atk;
    w += (aAtk ? lv : -lv) > 0 ? 1 : 0;
  }
console.log(
  `${A} vs ${B}: wins ${w}/${2 * N}, point edge per round ${(sum[0] / (2 * N)).toFixed(1)}, ${(t / Math.max(k, 1)).toFixed(0)} ms per move`,
);
