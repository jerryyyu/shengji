// Sheng Ji rules for two decks. Card codes match the Python engine: "H10", "S2", "LJ", "BJ".
export const RANKS = ['2', '3', '4', '5', '6', '7', '8', '9', '10', 'J', 'Q', 'K', 'A'];
export const SUITS = ['S', 'H', 'D', 'C'];
export const T = 'T';
export const KITTY = 8;

export const isJoker = (c) => c === 'LJ' || c === 'BJ';
export const rankOf = (c) => (isJoker(c) ? null : c.slice(1));
export const suitOf = (c) => (isJoker(c) ? null : c[0]);
export const points = (c) => {
  const r = rankOf(c);
  return r === '5' ? 5 : r === '10' || r === 'K' ? 10 : 0;
};
export const total = (cs) => cs.reduce((s, c) => s + points(c), 0);

export function makeDeck() {
  const one = [];
  for (const s of SUITS) for (const r of RANKS) one.push(s + r);
  one.push('LJ', 'BJ');
  return one.concat(one);
}
export function shuffle(a, rnd = Math.random) {
  for (let i = a.length - 1; i > 0; i--) {
    const j = Math.floor(rnd() * (i + 1));
    [a[i], a[j]] = [a[j], a[i]];
  }
  return a;
}
export function mulberry(seed) {
  return () => {
    seed |= 0;
    seed = (seed + 0x6d2b79f5) | 0;
    let t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}
export function counts(cards) {
  const m = new Map();
  for (const c of cards) m.set(c, (m.get(c) || 0) + 1);
  return m;
}

export class Ordering {
  constructor(trumpSuit, trumpRank) {
    this.suit = trumpSuit;
    this.rank = trumpRank;
    this.plain = RANKS.filter((r) => r !== trumpRank);
    this.eff = {};
    this.lvl = {};
    const base = trumpSuit ? this.plain.length : 0;
    for (const c of makeDeck()) {
      const trump = isJoker(c) || rankOf(c) === trumpRank || (trumpSuit && c[0] === trumpSuit);
      this.eff[c] = trump ? T : c[0];
      this.lvl[c] = !trump
        ? this.plain.indexOf(rankOf(c))
        : c === 'BJ'
          ? base + (trumpSuit ? 3 : 2)
          : c === 'LJ'
            ? base + (trumpSuit ? 2 : 1)
            : rankOf(c) === trumpRank
              ? trumpSuit && c[0] === trumpSuit
                ? base + 1
                : base
              : this.plain.indexOf(rankOf(c));
    }
  }
}

// Split same-suit cards into tractors, pairs and singles, longest run first.
// Each component: {len: pairs in the run (0 = single), top: highest level, cards}
export function decompose(cards, o) {
  cards = [...cards].sort();
  const byLevel = new Map(),
    singles = [];
  for (const [c, n] of counts(cards)) {
    if (n >= 2) {
      const l = o.lvl[c];
      byLevel.has(l) ? byLevel.get(l).push(c) : byLevel.set(l, [c]);
    } else singles.push(c);
  }
  const comps = [];
  while (byLevel.size) {
    const ls = [...byLevel.keys()].sort((a, b) => a - b);
    let best = [];
    for (let i = 0; i < ls.length;) {
      let j = i;
      while (j + 1 < ls.length && ls[j + 1] === ls[j] + 1) j++;
      if (j - i + 1 > best.length) best = ls.slice(i, j + 1);
      i = j + 1;
    }
    const out = [];
    for (const l of best) {
      const c = byLevel.get(l).shift();
      out.push(c, c);
      if (!byLevel.get(l).length) byLevel.delete(l);
    }
    comps.push({ len: best.length, top: best[best.length - 1], cards: out });
  }
  for (const c of singles) comps.push({ len: 0, top: o.lvl[c], cards: [c] });
  return comps.sort((a, b) => b.len - a.len || b.top - a.top);
}
export const shapeOf = (comps) => ({
  runs: comps
    .filter((c) => c.len)
    .map((c) => c.len)
    .sort((a, b) => b - a),
  singles: comps.filter((c) => !c.len).length,
});
export const pairCount = (cards) => {
  let n = 0;
  for (const k of counts(cards).values()) n += k >> 1;
  return n;
};
export const inSuit = (hand, eff, o) => hand.filter((c) => o.eff[c] === eff);
export function uniform(cards, o) {
  const e = o.eff[cards[0]];
  return cards.every((c) => o.eff[c] === e) ? e : null;
}
export function holds(hand, play) {
  const h = counts(hand);
  for (const [c, n] of counts(play)) if ((h.get(c) || 0) < n) return false;
  return true;
}
export function take(hand, play) {
  const r = [...hand];
  for (const c of play) r.splice(r.indexOf(c), 1);
  return r;
}

// Every tractor of exactly k pairs, lowest first.
export function tractors(cards, o, k) {
  const by = new Map();
  for (const [c, n] of counts(cards))
    if (n >= 2) {
      const l = o.lvl[c];
      by.has(l) ? by.get(l).push(c) : by.set(l, [c]);
    }
  const out = [];
  for (const s of [...by.keys()].sort((a, b) => a - b)) {
    let combos = [[]];
    for (let d = 0; d < k && combos.length; d++) {
      const cs = by.get(s + d);
      combos = cs ? combos.flatMap((x) => [...cs].sort().map((c) => [...x, c, c])) : [];
    }
    out.push(...combos);
  }
  return out;
}

// Lead check. Returns {cards, failed} where a beaten throw is cut down to its beaten part.
export function checkLead(play, hand, others, o) {
  if (!play.length || !holds(hand, play)) return { error: 'missing' };
  const eff = uniform(play, o);
  if (!eff) return { error: 'mixed' };
  const comps = decompose(play, o);
  if (comps.length === 1) return { cards: play };
  const low = new Map();
  for (const c of comps) if (!low.has(c.len) || c.top < low.get(c.len).top) low.set(c.len, c);
  const suited = others.map((h) => inSuit(h, eff, o));
  for (const len of [...low.keys()].sort((a, b) => a - b)) {
    const comp = low.get(len);
    for (const cs of suited) {
      const beaten =
        len === 0
          ? cs.some((c) => o.lvl[c] > comp.top)
          : len === 1
            ? [...counts(cs)].some(([c, n]) => n >= 2 && o.lvl[c] > comp.top)
            : tractors(cs, o, len).some((r) => o.lvl[r[r.length - 1]] > comp.top);
      if (beaten) return { cards: [...comp.cards], failed: true };
    }
  }
  return { cards: play };
}

// Follow check. Returns null when legal, otherwise {error, ...detail}.
export function checkFollow(play, hand, lead, o) {
  if (!play.length || !holds(hand, play)) return { error: 'missing' };
  if (play.length !== lead.length) return { error: 'count', n: lead.length };
  const eff = uniform(lead, o),
    h = inSuit(hand, eff, o),
    p = inSuit(play, eff, o);
  if (h.length >= lead.length) {
    if (p.length !== play.length) return { error: 'suit', eff };
    const ld = decompose(lead, o),
      leadPairs = ld.reduce((s, c) => s + c.len, 0);
    if (leadPairs && pairCount(play) < Math.min(leadPairs, pairCount(h))) return { error: 'pairs', eff };
    if (ld.length === 1 && ld[0].len >= 2 && tractors(h, o, ld[0].len).length && Math.max(...decompose(play, o).map((c) => c.len)) < ld[0].len)
      return { error: 'tractor', n: ld[0].len };
  } else if (!holds(play, h)) return { error: 'all', eff };
  return null;
}

// Highest top of the largest component over every way of matching the lead's shape, or null.
export function matchTop(cards, o, shape) {
  const { runs, singles } = shape;
  if (cards.length !== 2 * runs.reduce((a, b) => a + b, 0) + singles) return null;
  if (!runs.length) return Math.max(...cards.map((c) => o.lvl[c]));
  const pairs = new Map();
  for (const [c, n] of counts(cards)) if (n >= 2) pairs.set(o.lvl[c], (pairs.get(o.lvl[c]) || 0) + 1);
  const starts = [...pairs.keys()].sort((a, b) => a - b);
  const go = (i) => {
    if (i === runs.length) return 0;
    const k = runs[i];
    for (const s of i ? starts : [...starts].reverse()) {
      let ok = true;
      for (let d = 0; d < k; d++)
        if (!pairs.get(s + d)) {
          ok = false;
          break;
        }
      if (!ok) continue;
      for (let d = 0; d < k; d++) pairs.set(s + d, pairs.get(s + d) - 1);
      if (go(i + 1) !== null) return s + k - 1;
      for (let d = 0; d < k; d++) pairs.set(s + d, pairs.get(s + d) + 1);
    }
    return null;
  };
  return go(0);
}
export function beats(ch, lead, incSuit, incTop, o) {
  const eff = uniform(ch, o);
  if (!eff) return null;
  const top = ch.length === 1 && lead.length === 1 ? o.lvl[ch[0]] : matchTop(ch, o, shapeOf(decompose(lead, o)));
  if (top === null) return null;
  if (eff === incSuit) return top > incTop ? { suit: eff, top } : null;
  return eff === T ? { suit: T, top } : null;
}
// plays: [{seat, cards}] in order. Returns {seat, suit, top}.
export function winnerOf(plays, o) {
  const lead = plays[0].cards;
  let w = { seat: plays[0].seat, suit: uniform(lead, o), top: decompose(lead, o)[0].top };
  for (const p of plays.slice(1)) {
    const b = beats(p.cards, lead, w.suit, w.top, o);
    if (b) w = { seat: p.seat, ...b };
  }
  return w;
}

export function bidStrength(cards, rank) {
  if (cards.length === 1) return rankOf(cards[0]) === rank ? 1 : 0;
  if (cards.length !== 2 || cards[0] !== cards[1]) return 0;
  return cards[0] === 'BJ' ? 4 : cards[0] === 'LJ' ? 3 : rankOf(cards[0]) === rank ? 2 : 0;
}

export class Round {
  constructor(rank, banker, rnd = Math.random, deck = null) {
    this.deck = deck || shuffle(makeDeck(), rnd);
    this.hands = [[], [], [], []];
    this.kitty = this.deck.slice(100);
    this.pos = 0;
    this.rank = rank;
    this.banker = banker;
    this.phase = 'deal';
    this.turn = null;
    this.bid = null;
    this.o = null;
    this.buried = [];
    this.plays = [];
    this.history = [];
    this.atk = 0;
    this.kittyBonus = 0;
    this.leader = null;
    this.flipped = null;
  }
  attacks(seat) {
    return seat % 2 !== this.banker % 2;
  }
  deal() {
    const seat = this.pos % 4,
      card = this.deck[this.pos++];
    this.hands[seat].push(card);
    if (this.pos === 100) this.phase = 'bid';
    return { seat, card };
  }
  bidOptions(seat) {
    if (this.phase !== 'deal' && this.phase !== 'bid') return [];
    const cur = this.bid ? this.bid.strength : 0,
      out = [];
    for (const [c, n] of [...counts(this.hands[seat])].sort((a, b) => (a[0] < b[0] ? -1 : 1))) {
      if (rankOf(c) === this.rank) {
        if (cur < 1) out.push([c]);
        if (n >= 2 && cur < 2) out.push([c, c]);
      }
      if (isJoker(c) && n >= 2 && cur < (c === 'LJ' ? 3 : 4)) out.push([c, c]);
    }
    return out;
  }
  makeBid(seat, cards) {
    const strength = bidStrength(cards, this.rank);
    if (!holds(this.hands[seat], cards) || strength <= (this.bid ? this.bid.strength : 0)) return false;
    this.bid = { seat, cards, strength };
    return true;
  }
  closeBids() {
    let suit;
    if (this.bid) {
      suit = suitOf(this.bid.cards[0]);
      if (this.banker === null) this.banker = this.bid.seat;
    } else {
      this.flipped = this.kitty.find((c) => !isJoker(c)) || null;
      suit = suitOf(this.flipped || 'LJ');
      if (this.banker === null) this.banker = 0;
    }
    this.o = new Ordering(suit, this.rank);
    this.hands[this.banker].push(...this.kitty);
    this.phase = 'bury';
    this.turn = this.banker;
  }
  bury(cards) {
    if (cards.length !== KITTY || !holds(this.hands[this.banker], cards)) return false;
    this.hands[this.banker] = take(this.hands[this.banker], cards);
    this.buried = [...cards];
    this.phase = 'play';
    this.leader = this.turn = this.banker;
    return true;
  }
  // Why a selection can't be played now, or null.
  why(seat, cards) {
    if (this.plays.length) return checkFollow(cards, this.hands[seat], this.plays[0].cards, this.o);
    const r = checkLead(cards, this.hands[seat], [], this.o);
    return r.error ? r : null;
  }
  // Returns {cards, failed, trick?}; trick is set when this play completes one.
  play(seat, cards) {
    let failed = false;
    if (!this.plays.length) {
      const r = checkLead(
        cards,
        this.hands[seat],
        this.hands.filter((_, i) => i !== seat),
        this.o,
      );
      if (r.error) throw new Error(r.error);
      cards = r.cards;
      failed = !!r.failed;
    } else {
      const e = checkFollow(cards, this.hands[seat], this.plays[0].cards, this.o);
      if (e) throw new Error(e.error);
    }
    this.hands[seat] = take(this.hands[seat], cards);
    this.plays.push({ seat, cards: [...cards] });
    if (this.plays.length < 4) {
      this.turn = (seat + 1) % 4;
      return { cards, failed };
    }
    const w = winnerOf(this.plays, this.o).seat;
    const trick = { leader: this.leader, plays: this.plays, winner: w, points: total(this.plays.flatMap((p) => p.cards)) };
    if (this.attacks(w)) this.atk += trick.points;
    this.history.push(trick);
    this.plays = [];
    this.leader = this.turn = w;
    if (!this.hands.some((h) => h.length)) {
      if (this.attacks(w)) {
        this.kittyBonus = total(this.buried) * 2 * trick.plays[0].cards.length;
        this.atk += this.kittyBonus;
      }
      this.phase = 'end';
      this.turn = null;
      trick.last = true;
    }
    return { cards, failed, trick };
  }
}

// Score a finished round against team levels (indices into RANKS). Teams: 0 = seats 0 and 2.
export function settle(levels, banker, atk) {
  const bt = banker % 2,
    win = atk >= 80 ? 1 - bt : bt;
  const gain = atk >= 80 ? Math.floor((atk - 80) / 40) : atk === 0 ? 3 : atk < 40 ? 2 : 1;
  const over = win === bt && levels[bt] === 12,
    next = [...levels];
  if (!over) next[win] = Math.min(12, next[win] + gain);
  return { winner: win, gain, over, levels: next, banker: (banker + (atk >= 80 ? 1 : 2)) % 4 };
}
