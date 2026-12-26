// Bots. "smart" counts cards and voids; "deep" also deals out hidden hands and plays each option to the end.
import {
  SUITS,
  T,
  rankOf,
  isJoker,
  points,
  total,
  makeDeck,
  shuffle,
  counts,
  decompose,
  shapeOf,
  pairCount,
  inSuit,
  uniform,
  take,
  tractors,
  checkFollow,
  checkLead,
  beats,
  winnerOf,
} from './rules.js';

export function wantBid(round, seat, final, bar = 8) {
  let best = null,
    score = 0;
  const hand = round.hands[seat];
  for (const opt of round.bidOptions(seat)) {
    const c = opt[0];
    let s;
    if (isJoker(c)) {
      const n = hand.filter((x) => rankOf(x) === round.rank).length;
      s = n >= 3 ? 14 + n : 0;
    } else s = hand.filter((x) => isJoker(x) || rankOf(x) === round.rank || x[0] === c[0]).length + (opt.length === 2 ? 2 : 0);
    if (s > score) {
      best = opt;
      score = s;
    }
  }
  // Overturning a partner's bid needs a much better hand.
  if (round.bid && round.bid.seat % 2 === seat % 2) bar += 5;
  return score >= (final ? bar - 2 : bar) ? best : null;
}

export function pickBury(hand, o) {
  const cnt = counts(hand),
    len = {},
    top = o.plain.length - 1;
  for (const c of hand) len[o.eff[c]] = (len[o.eff[c]] || 0) + 1;
  const strong = (len[T] || 0) >= 11 && cnt.has('BJ'),
    weak = (len[T] || 0) < 9 || !cnt.has('BJ');
  const mult = strong ? 1.5 : weak ? 6 : 2.5;
  const keep = (c) => {
    const s = o.eff[c],
      l = o.lvl[c];
    if (s === T) return 100 + l;
    const n = len[s];
    return l + (l >= top ? 40 : 0) + (cnt.get(c) >= 2 ? 25 : 0) + points(c) * mult - (n <= 3 ? [0, 15, 12, 8][n] : (8 - Math.min(n, 8)) * 0.5);
  };
  return [...hand].sort((a, b) => keep(a) - keep(b)).slice(0, 8);
}

// What a seat can know from public play plus its own cards.
export class Memory {
  constructor(v, seat) {
    const o = v.o;
    this.o = o;
    this.unseen = counts(makeDeck());
    this.voids = [new Set(), new Set(), new Set(), new Set()];
    const see = (c) => {
      const n = this.unseen.get(c) - 1;
      n > 0 ? this.unseen.set(c, n) : this.unseen.delete(c);
    };
    for (const t of v.plays.length ? [...v.history, { plays: v.plays }] : v.history) {
      const eff = o.eff[t.plays[0].cards[0]];
      for (const p of t.plays) {
        p.cards.forEach(see);
        if (p.cards.some((c) => o.eff[c] !== eff)) this.voids[p.seat].add(eff);
      }
    }
    v.hands[seat].forEach(see);
    if (seat === v.banker) v.buried.forEach(see);
  }
  boss(c) {
    for (const u of this.unseen.keys()) if (this.o.eff[u] === this.o.eff[c] && this.o.lvl[u] > this.o.lvl[c]) return false;
    return true;
  }
  bossPair(c) {
    for (const [u, n] of this.unseen) if (n >= 2 && this.o.eff[u] === this.o.eff[c] && this.o.lvl[u] > this.o.lvl[c]) return false;
    return true;
  }
  trumpsOut() {
    for (const u of this.unseen.keys()) if (this.o.eff[u] === T) return true;
    return false;
  }
  ruffable(s, seats) {
    return s !== T && this.trumpsOut() && seats.some((x) => this.voids[x].has(s) && !this.voids[x].has(T));
  }
  beatable(suit, top, seats) {
    for (const s of seats) {
      if (this.voids[s].has(suit)) {
        if (suit !== T && !this.voids[s].has(T) && this.trumpsOut()) return true;
        continue;
      }
      for (const u of this.unseen.keys()) if (this.o.eff[u] === suit && this.o.lvl[u] > top) return true;
    }
    return false;
  }
}

function lowest(cards, o, mode) {
  const n = {};
  for (const c of cards) n[o.eff[c]] = (n[o.eff[c]] || 0) + 1;
  let best = null,
    bk = Infinity;
  for (const c of cards) {
    const t = o.eff[c] === T ? 1 : 0;
    const k =
      mode === 'feed'
        ? -points(c) * 1000 + t * 100 + o.lvl[c]
        : t * 1e4 + (mode === 'safe' && points(c) ? 5e3 : 0) + (t ? 0 : n[o.eff[c]] * 20) + o.lvl[c];
    if (k < bk) {
      bk = k;
      best = c;
    }
  }
  return best;
}
export function forcedFollow(hand, lead, o, feed) {
  const n = lead.length,
    h = inSuit(hand, uniform(lead, o), o),
    mode = feed ? 'feed' : 'safe';
  if (n === 1) return [lowest(h.length ? h : hand, o, mode)];
  let out = [],
    pool;
  if (h.length >= n) {
    pool = [...h];
    const ld = decompose(lead, o);
    if (ld.length === 1 && ld[0].len >= 2) {
      const r = tractors(pool, o, ld[0].len);
      if (r.length) {
        out = [...r[0]];
        pool = take(pool, out);
      }
    }
    let need =
      Math.min(
        ld.reduce((s, c) => s + c.len, 0),
        pairCount(h),
      ) - pairCount(out);
    for (const c of [...counts(pool)]
      .filter((x) => x[1] >= 2)
      .map((x) => x[0])
      .sort((a, b) => (feed ? points(b) - points(a) || o.lvl[a] - o.lvl[b] : o.lvl[a] - o.lvl[b])))
      if (need-- > 0) {
        out.push(c, c);
        pool = take(pool, [c, c]);
      }
  } else {
    out = [...h];
    pool = take(hand, out);
  }
  while (out.length < n) {
    const c = lowest(pool, o, mode);
    out.push(c);
    pool.splice(pool.indexOf(c), 1);
  }
  return out;
}
export function cheapestWin(hand, lead, w, o) {
  const ld = decompose(lead, o),
    ls = uniform(lead, o),
    h = inSuit(hand, ls, o);
  const pick = (cards, min) => {
    if (ld[0].len === 0) {
      const c = cards.filter((c) => o.lvl[c] > min).sort((a, b) => o.lvl[a] - o.lvl[b]);
      return c.length ? [c[0]] : null;
    }
    if (ld[0].len === 1) {
      const c = [...counts(cards)]
        .filter(([c, n]) => n >= 2 && o.lvl[c] > min)
        .map((x) => x[0])
        .sort((a, b) => o.lvl[a] - o.lvl[b]);
      return c.length ? [c[0], c[0]] : null;
    }
    return tractors(cards, o, ld[0].len).find((r) => o.lvl[r[r.length - 1]] > min) || null;
  };
  if (ld.length > 1) {
    if (ls === T || h.length) return null;
    let pool = inSuit(hand, T, o),
      out = [];
    if (pool.length < lead.length) return null;
    const { runs, singles } = shapeOf(ld);
    for (const k of runs) {
      const need = w.suit === T && !out.length ? w.top : -1;
      const r = tractors(pool, o, k).find((r) => o.lvl[r[r.length - 1]] > need);
      if (!r) return null;
      out.push(...r);
      pool = take(pool, r);
    }
    for (let i = 0; i < singles; i++) {
      const c =
        !runs.length && !i && w.suit === T ? pool.filter((c) => o.lvl[c] > w.top).sort((a, b) => o.lvl[a] - o.lvl[b])[0] : lowest(pool, o, 'safe');
      if (!c) return null;
      out.push(c);
      pool = take(pool, [c]);
    }
    return beats(out, lead, w.suit, w.top, o) ? out : null;
  }
  if (h.length >= lead.length) return w.suit === ls ? pick(h, w.top) : null;
  if (h.length || ls === T) return null;
  const tr = inSuit(hand, T, o);
  return tr.length >= lead.length ? pick(tr, w.suit === T ? w.top : -1) : null;
}

export function smartLead(v, seat, mem = new Memory(v, seat)) {
  const o = v.o,
    hand = v.hands[seat],
    opps = [(seat + 1) % 4, (seat + 3) % 4];
  const by = {};
  for (const s of [...SUITS, T]) by[s] = inSuit(hand, s, o);
  let thr = null,
    bp = null,
    bs = null,
    tr = null;
  const better = (a, b) =>
    !b || a.len > b.len || (a.len === b.len && (total(a.cards) > total(b.cards) || (total(a.cards) === total(b.cards) && a.top > b.top)));
  for (const s of SUITS) {
    if (!by[s].length || mem.ruffable(s, opps)) continue;
    const comps = decompose(by[s], o);
    const boss = comps.filter((c) => (c.len ? mem.bossPair(c.cards[c.cards.length - 1]) : mem.boss(c.cards[0])));
    if (boss.length >= 2) {
      const cs = boss.flatMap((c) => c.cards);
      if (!thr || cs.length > thr.length) thr = cs;
    }
    for (const c of boss)
      if (c.len) {
        if (better(c, bp)) bp = c;
      } else if (better(c, bs)) bs = c;
    for (const c of comps) if (c.len >= 2 && (!tr || c.len > tr.len)) tr = c;
  }
  if (thr) return thr;
  if (bp) return [...bp.cards];
  if (tr) return [...tr.cards];
  if (bs) return [...bs.cards];
  if (hand.length <= 12) {
    const p = [...counts(by[T])]
      .filter((x) => x[1] >= 2)
      .map((x) => x[0])
      .sort((a, b) => o.lvl[b] - o.lvl[a]);
    if (p.length) return [p[0], p[0]];
  }
  const safe = SUITS.filter((s) => by[s].length && !mem.ruffable(s, opps));
  const pairs = safe.flatMap((s) => [...counts(by[s])].filter((x) => x[1] >= 2).map((x) => x[0])).sort((a, b) => o.lvl[b] - o.lvl[a]);
  if (pairs.length && o.lvl[pairs[0]] >= o.plain.length - 5) return [pairs[0], pairs[0]];
  for (const s of safe) if (by[s].length <= 2) return [lowest(by[s], o, 'safe')];
  const long = (safe.length ? safe : SUITS.filter((s) => by[s].length)).sort((a, b) => by[b].length - by[a].length)[0];
  if (long) {
    const np = by[long].filter((c) => !points(c));
    return [safe.length && np.length ? np.sort((a, b) => o.lvl[b] - o.lvl[a])[0] : lowest(by[long], o, 'safe')];
  }
  return [lowest(by[T], o, 'safe')];
}
export function smartFollow(v, seat, mem = new Memory(v, seat)) {
  const o = v.o,
    hand = v.hands[seat],
    lead = v.plays[0].cards,
    w = winnerOf(v.plays, o);
  const left = [];
  for (let i = v.plays.length + 1; i < 4; i++) left.push((v.plays[0].seat + i) % 4);
  const opps = left.filter((s) => s % 2 !== seat % 2);
  if (w.seat % 2 === seat % 2) return forcedFollow(hand, lead, o, !mem.beatable(w.suit, w.top, opps));
  const win = cheapestWin(hand, lead, w, o);
  if (win) {
    const pts = v.plays.reduce((s, p) => s + total(p.cards), 0),
      ws = o.eff[win[0]],
      ruff = ws === T && uniform(lead, o) !== T;
    if (!ruff) {
      if (!(ws === T && !pts && Math.min(...win.map((c) => o.lvl[c])) >= o.plain.length)) return win;
    } else if (pts >= (hand.length <= 6 ? 0 : 10) || (pts > 0 && !mem.beatable(T, decompose(win, o)[0].top, opps))) return win;
  }
  return forcedFollow(hand, lead, o, false);
}
export function smart(v, seat) {
  const mem = new Memory(v, seat);
  if (!v.plays.length) return smartLead(v, seat, mem);
  const p = smartFollow(v, seat, mem);
  return checkFollow(p, v.hands[seat], v.plays[0].cards, v.o) ? forcedFollow(v.hands[seat], v.plays[0].cards, v.o, false) : p;
}

// ---- search ----
// A view is a plain object: {o, hands, plays, history, banker, buried, atk}. Only hands[seat] and public facts are read.
export function viewOf(r, seat) {
  return {
    suit: r.o.suit,
    rank: r.o.rank,
    sizes: r.hands.map((h) => h.length),
    hand: r.hands[seat],
    plays: r.plays,
    history: r.history.map((t) => ({ plays: t.plays })),
    banker: r.banker,
    buried: seat === r.banker ? r.buried : [],
    atk: r.atk,
    bid: r.bid,
  };
}
function sample(view, seat, mem, o, rnd) {
  const pool = [];
  for (const [c, n] of mem.unseen) for (let i = 0; i < n; i++) pool.push(c);
  for (let tries = 0; tries < 30; tries++) {
    shuffle(pool, rnd);
    // Hardest cards to place go first.
    const slots = [0, 1, 2, 3, 4].map((i) => (i === seat ? 0 : i === 4 ? (view.buried.length ? 0 : 8) : view.sizes[i]));
    const hands = [[], [], [], [], []];
    hands[seat] = view.hand;
    const can = (c) => [0, 1, 2, 3, 4].filter((i) => slots[i] > 0 && (i === 4 || !mem.voids[i].has(o.eff[c])));
    let rest = [...pool];
    if (view.bid && view.bid.seat !== seat)
      for (const c of view.bid.cards) {
        const i = rest.indexOf(c),
          s = view.bid.seat;
        const gone = [...view.history, { plays: view.plays }].some((t) => t.plays.some((p) => p.seat === s && p.cards.includes(c)));
        if (i >= 0 && !gone && slots[s] > 0 && s !== view.banker) {
          hands[s].push(c);
          slots[s]--;
          rest.splice(i, 1);
        }
      }
    const order = rest.map((c) => [can(c).length, c]).sort((a, b) => a[0] - b[0]);
    let ok = true;
    for (const [, c] of order) {
      const cs = can(c);
      if (!cs.length) {
        ok = false;
        break;
      }
      let r = rnd() * cs.reduce((s, i) => s + slots[i], 0),
        i = 0;
      while (i < cs.length - 1 && (r -= slots[cs[i]]) > 0) i++;
      hands[cs[i]].push(c);
      slots[cs[i]]--;
    }
    if (ok) return { hands: hands.slice(0, 4), buried: view.buried.length ? view.buried : hands[4] };
  }
  return null;
}
export function quick(v, seat) {
  // light rollout policy
  const o = v.o,
    hand = v.hands[seat];
  if (!v.plays.length) {
    const comps = [];
    for (const s of [...SUITS, T]) {
      const cs = inSuit(hand, s, o);
      if (cs.length) comps.push(...decompose(cs, o).map((c) => ({ ...c, s })));
    }
    const top = o.plain.length - 1;
    const val = (c) =>
      (c.len >= 2
        ? 60 + c.len * 10
        : c.len
          ? 20 + c.top
          : c.top >= top && c.s !== T
            ? 45
            : c.s === T
              ? 2 + c.top * 0.1
              : 12 - c.top * 0.3 - total(c.cards)) - (c.s === T && c.len ? 8 : 0);
    let b = comps[0],
      bv = -1e9;
    for (const c of comps) {
      const x = val(c);
      if (x > bv) {
        bv = x;
        b = c;
      }
    }
    return b.cards;
  }
  const lead = v.plays[0].cards,
    w = winnerOf(v.plays, o),
    last = v.plays.length === 3;
  if (w.seat % 2 === seat % 2) return forcedFollow(hand, lead, o, last || w.suit === T || w.top >= o.plain.length - 1);
  const win = cheapestWin(hand, lead, w, o);
  if (win) {
    const pts = v.plays.reduce((s, p) => s + total(p.cards), 0);
    if (o.eff[win[0]] !== T || uniform(lead, o) === T || pts >= 10 || (last && pts)) return win;
  }
  return forcedFollow(hand, lead, o, false);
}
function rollout(world, view, seat, first, o) {
  const v = { o, hands: world.hands.map((h) => [...h]), plays: view.plays.map((p) => ({ ...p })) };
  let atk = view.atk,
    turn = seat,
    cards = first;
  const isAtk = (s) => s % 2 !== view.banker % 2;
  for (;;) {
    if (!v.plays.length && cards.length > 1) {
      const r = checkLead(
        cards,
        v.hands[turn],
        v.hands.filter((_, i) => i !== turn),
        o,
      );
      if (r.cards) cards = r.cards;
    }
    v.hands[turn] = take(v.hands[turn], cards);
    v.plays.push({ seat: turn, cards });
    if (v.plays.length === 4) {
      const w = winnerOf(v.plays, o).seat,
        n = v.plays[0].cards.length;
      if (isAtk(w)) atk += v.plays.reduce((s, p) => s + total(p.cards), 0);
      v.plays = [];
      turn = w;
      if (!v.hands[w].length) {
        if (isAtk(w)) atk += total(world.buried) * 2 * n;
        break;
      }
    } else turn = (turn + 1) % 4;
    cards = quick(v, turn);
  }
  // Reward follows the level table so that thresholds matter, with raw points as a tie-break.
  const lv = atk >= 80 ? 1 + Math.floor((atk - 80) / 40) : atk === 0 ? -3.2 : atk < 40 ? -2.2 : -1.2;
  const u = lv * 40 + atk * 0.5;
  return isAtk(seat) ? u : -u;
}
function options(v, seat, mem) {
  const o = v.o,
    hand = v.hands[seat],
    seen = new Set(),
    out = [];
  const add = (cs) => {
    if (!cs || !cs.length) return;
    const k = [...cs].sort().join();
    if (seen.has(k)) return;
    if (v.plays.length && checkFollow(cs, hand, v.plays[0].cards, o)) return;
    seen.add(k);
    out.push([...cs]);
  };
  add(smart(v, seat));
  if (!v.plays.length) {
    add(quick(v, seat));
    for (const s of [...SUITS, T]) {
      const cs = inSuit(hand, s, o);
      if (!cs.length) continue;
      const d = decompose(cs, o);
      add(d[0].cards);
      const sg = d.filter((c) => !c.len);
      if (sg.length) {
        add(sg[0].cards);
        add(sg[sg.length - 1].cards);
      }
      const pr = d.filter((c) => c.len === 1);
      if (pr.length) add(pr[pr.length - 1].cards);
    }
  } else {
    const lead = v.plays[0].cards;
    add(forcedFollow(hand, lead, o, true));
    add(forcedFollow(hand, lead, o, false));
    add(cheapestWin(hand, lead, winnerOf(v.plays, o), o));
    if (lead.length === 1) {
      const h = inSuit(hand, uniform(lead, o), o),
        src = (h.length ? h : hand).slice().sort((a, b) => o.lvl[a] - o.lvl[b]);
      add([src[0]]);
      add([src[src.length - 1]]);
      add([src[src.length >> 1]]);
    }
  }
  return out.slice(0, 9);
}
export function deep(view, seat, o, budgetMs = 350, rnd = Math.random) {
  const v = { o, hands: [[], [], [], []], plays: view.plays, history: view.history, banker: view.banker, buried: view.buried };
  v.hands[seat] = view.hand;
  const mem = new Memory(v, seat),
    opts = options(v, seat, mem);
  if (opts.length < 2) return opts[0];
  const sum = opts.map(() => 0),
    t0 = performance.now();
  let n = 0;
  while (n < 6 || (n < 60 && performance.now() - t0 < budgetMs)) {
    const w = sample(view, seat, mem, o, rnd);
    if (!w) break;
    opts.forEach((p, i) => {
      sum[i] += rollout(w, view, seat, p, o);
    });
    n++;
    if (performance.now() - t0 > budgetMs * 4) break;
  }
  sum[0] += n * 1.5; // the counted-card choice wins near-ties
  let b = 0;
  for (let i = 1; i < opts.length; i++) if (sum[i] > sum[b]) b = i;
  return opts[b];
}
