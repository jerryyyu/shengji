// Replays rounds recorded from the Python engine and compares every verdict. node test/rules.mjs ref.json
import fs from 'fs';
import { Round, settle } from '../js/rules.js';
const recs = JSON.parse(fs.readFileSync(process.argv[2]));
let probes = 0,
  bad = 0,
  failed = 0;
const eq = (a, b, m) => {
  if (JSON.stringify(a) !== JSON.stringify(b)) {
    if (bad++ < 8) console.log(m, JSON.stringify(a), JSON.stringify(b));
  }
};
for (const [g, x] of recs.entries()) {
  const r = new Round(x.rank, x.banker, Math.random, x.deck);
  let b = 0;
  for (let i = 0; i < 100; i++) {
    r.deal();
    if (x.bids[b]?.[0] === i) {
      eq(r.makeBid(x.bids[b][1], x.bids[b][2]), true, 'bid');
      b++;
    }
  }
  r.closeBids();
  eq(r.o.suit, x.trump, 'trump');
  eq(r.banker, x.b2, 'banker');
  eq(r.bury(x.bury), true, 'bury');
  let pi = 0;
  x.plays.forEach(([s, p], i) => {
    eq(r.turn, s, 'turn');
    for (; pi < x.probes.length && x.probes[pi][0] === i; pi++) {
      const [, q, v] = x.probes[pi];
      probes++;
      const why = r.why(s, q);
      eq(!!why, v === 0, `g${g} legal ${q} lead ${r.plays[0]?.cards}`);
      if (!why && !r.plays.length) {
        const c = Object.assign(Object.create(Round.prototype), r);
        c.plays = [];
        c.hands = [...r.hands];
        c.history = [...r.history];
        const o = c.play(s, q);
        if (o.failed) failed++;
        eq([...o.cards].sort(), v, 'throw');
      }
    }
    r.play(s, p);
  });
  r.history.forEach((t, i) => {
    eq(t.winner, x.winners[i][0], 'win');
    eq(t.points, x.winners[i][1], 'pts');
  });
  eq(r.atk, x.atk, 'atk');
  eq(r.kittyBonus, x.kb, 'kitty');
  const z = settle(x.settle[0], r.banker, r.atk);
  eq([z.winner, z.gain, z.banker, z.levels, z.over], x.settle.slice(1), 'settle');
}
console.log(`${recs.length} rounds, ${probes} selections, ${failed} failed throws, ${bad} mismatches`);
process.exit(bad ? 1 : 0);
