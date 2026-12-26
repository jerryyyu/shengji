import {
  Round,
  RANKS,
  SUITS,
  T as TR,
  rankOf,
  isJoker,
  points,
  settle,
  inSuit,
  uniform,
  counts,
  decompose,
  pairCount,
  checkFollow,
} from './rules.js';
import { wantBid, pickBury, smart, quick, viewOf } from './ai.js';
import { World } from './world.js';
import { Sound } from './sound.js';
import { T, SUIT, fmt } from './text.js';
const $ = (s) => document.querySelector(s),
  esc = (s) => String(s).replace(/[&<>"]/g, (c) => `&#${c.charCodeAt(0)};`);
const load = (k, d) => {
    try {
      return { ...d, ...JSON.parse(localStorage.getItem(k) || '{}') };
    } catch {
      return d;
    }
  },
  save = (k, v) => {
    try {
      localStorage.setItem(k, JSON.stringify(v));
    } catch {
      /* storage may be blocked */
    }
  };
const small = matchMedia('(max-width:900px),(pointer:coarse)').matches,
  Q = new URLSearchParams(location.search);
const set = load('steep.set', {
  sound: 80,
  weather: 55,
  music: 45,
  speed: 1,
  bots: 1,
  four: false,
  still: matchMedia('(prefers-reduced-motion:reduce)').matches,
  quality: 0,
  lang: /^zh/i.test(navigator.language) ? 'zh' : 'en',
  taught: {},
});
let match = load('steep.match', { levels: [0, 0], banker: null, hands: 0, live: false });
const t = (k) => T[set.lang][k],
  SPEED = [0.7, 1, 1.7];
const snd = new Sound(set);
let W,
  acting = -1,
  round = null,
  busy = null,
  selectable = false,
  focus = -1,
  epoch = 0,
  playable = null,
  seedSay = [0, 0, 0, 0];

// ---- text helpers ----
const eff = (e) => (e === TR ? t('trumpS') : SUIT[e]),
  card = (c) =>
    c === 'BJ'
      ? set.lang === 'zh'
        ? '大王'
        : 'Big Joker'
      : c === 'LJ'
        ? set.lang === 'zh'
          ? '小王'
          : 'Small Joker'
        : `${SUIT[c[0]]}${c.slice(1)}`;
const cards = (cs) => {
  const m = counts(cs);
  return [...m].map(([c, n]) => (n > 1 ? `${card(c)} ${card(c)}` : card(c))).join(' ');
};
const tint = (s) => esc(s).replace(/([♥♦])/g, '<span class="red">$1</span>');
const team = (i) => t(i ? 'them' : 'us');

// ---- small UI ----
let noteT = 0;
// Points travel from the trick to the pitcher.
function gain(n, seat) {
  const d = document.createElement('div'),
    [ax, az] = W.anchor(seat),
    [x, y] = W.project(ax, 0.1, az),
    [X, Y] = W.project(W.cupHome[0], 0.45, W.cupHome[1]);
  d.className = 'gain';
  d.textContent = `+${n}`;
  $('#ui').prepend(d);
  const at = (a, b, s) => `translate(${a}px,${b}px) translate(-50%,-50%) scale(${s})`;
  const an = d.animate(
    [
      { transform: at(x, y, 0.7), opacity: 0 },
      { transform: at(x, y - 26, 1.15), opacity: 1, offset: 0.25 },
      { transform: at(X, Y, 0.75), opacity: 1, offset: 0.9 },
      { transform: at(X, Y, 0.4), opacity: 0 },
    ],
    { duration: 950 / SPEED[set.speed], easing: 'cubic-bezier(.5,0,.4,1)' },
  );
  an.onfinish = an.oncancel = () => d.remove();
}
function note(s, ms = 2600) {
  const n = $('#note');
  n.innerHTML = tint(s);
  n.classList.add('on');
  clearTimeout(noteT);
  noteT = setTimeout(() => n.classList.remove('on'), ms);
}
let cue = '';
function bar(list) {
  const b = $('#bar'),
    c = document.createElement('p');
  c.innerHTML = tint(cue);
  if (!list.length || !cue) c.hidden = true;
  if (!list.length) cue = '';
  b.replaceChildren(
    c,
    ...list.map((o) => {
      const e = document.createElement('button');
      e.className = 'btn' + (o.go ? ' go' : '');
      e.id = 'act-' + o.id;
      e.innerHTML = tint(o.label);
      if (o.off) e.setAttribute('aria-disabled', 'true');
      e.onclick = () => {
        snd.play('tap');
        o.run();
      };
      return e;
    }),
  );
}
function say(s, text, ms = 1700) {
  const el = $('#tag' + s);
  if (!el) return;
  el.querySelector('.say')?.remove();
  const d = document.createElement('div');
  d.className = 'say';
  d.innerHTML = tint(text);
  el.append(d);
  const n = ++seedSay[s];
  setTimeout(() => {
    if (seedSay[s] === n) d.remove();
  }, ms);
}
const coachQ = [];
function coach(k, ...a) {
  if (set.taught[k] || coachQ.some((q) => q[0] === k)) return;
  coachQ.push([k, a]);
  if (coachQ.length === 1) showCoach();
}
function showCoach() {
  const c = $('#coach');
  if (!coachQ.length) {
    c.hidden = true;
    return;
  }
  const [k, a] = coachQ[0];
  c.querySelector('p').innerHTML = tint(fmt(t(k), ...a));
  const b = c.querySelector('button');
  b.textContent = t('gotit');
  b.onclick = () => {
    snd.play('tap');
    set.taught[k] = 1;
    save('steep.set', set);
    coachQ.shift();
    showCoach();
  };
  c.hidden = false;
}
function dropCoach(k) {
  const i = coachQ.findIndex((q) => q[0] === k);
  if (i >= 0) {
    set.taught[k] = 1;
    save('steep.set', set);
    coachQ.splice(i, 1);
    showCoach();
  }
}
function hud() {
  const on = !!round;
  $('#hud').hidden = $('#corner').hidden = !on;
  $('#score').hidden = !(on && round.o);
  if (!on) return;
  const r = round,
    el = $('#trump'),
    suit = r.o ? r.o.suit : r.bid ? r.bid.cards[0][0] : null,
    known = r.o || r.bid,
    nt = known && (r.o ? !r.o.suit : isJoker(r.bid.cards[0]));
  el.innerHTML = `<div class="tile">${esc(r.rank)}<em>${known ? (nt ? '–' : tint(SUIT[suit])) : ''}</em></div><div>${t('trump')}${nt ? `, ${t('none')}` : ''}<small>${r.o ? (r.banker === 0 || r.banker === 2 ? t('holding') : t('attacking')) : ''}</small></div>`;
  $('#levels').innerHTML = [0, 1].map((i) => `<div><i class="t${i}"></i><b>${RANKS[match.levels[i]]}</b>${team(i)}</div>`).join('');
  tagText();
}
function tagText() {
  for (const s of [1, 2, 3]) {
    let e = $('#tag' + s);
    if (!e) {
      e = document.createElement('div');
      e.id = 'tag' + s;
      e.append(document.createElement('span'));
      $('#tags').append(e);
    }
    e.firstChild.textContent = t('names')[s];
    e.hidden = !round;
  }
}
function score(p, hit) {
  const e = $('#score');
  e.innerHTML = `<i>${t('attackers')}</i>${p}<small> / 80</small>`;
  if (hit) {
    e.classList.remove('hit');
    void e.offsetWidth;
    e.classList.add('hit');
  }
}
function place() {
  // pin labels to things in the room
  if (!round || !W.cam) return;
  for (const s of [1, 2, 3]) {
    const e = $('#tag' + s),
      [x, z] = W.petPos(s),
      P = W.pets[s],
      low = s !== 2 && W.k < 0.5,
      [a, b] = low ? W.project(x, P.top * 0.86 + 0.12, z) : s === 1 ? W.project(x + 0.66, 0.62, z + 0.1) : W.project(x, P.top * 0.86 + 0.16, z);
    if (e) {
      e.style.left = `${Math.max(46, Math.min(innerWidth - 46, a))}px`;
      e.style.top = `${Math.max(66, b - 14)}px`;
      e.classList.toggle('low', low);
      e.classList.toggle('on', acting === s && round.phase === 'play');
    }
  }
  const [x, y] = W.project(W.cupHome[0], 0.8, W.cupHome[1]);
  $('#tags').classList.toggle('hush', W.pour?.kind === 'pet');
  $('#score').style.left = `${x}px`;
  $('#score').style.top = `${y + 4}px`;
}
function barHeight() {
  const m = W.hm || W.handMetrics(25),
    n = W.hand?.length || 25,
    two = m.rows > 1 && n > 11;
  const top = two ? m.h * (0.92 + 0.5) : m.h * (0.32 + 0.5);
  document.documentElement.style.setProperty('--bar', `${Math.round(((top + m.h * 0.17) / (2 * m.hh)) * innerHeight + 8)}px`);
}

// ---- time ----
class Gone extends Error {}
const alive = (e) => {
  if (e !== epoch) throw new Gone();
};
const wait = async (ms) => {
  const e = epoch;
  await W.tween(ms / 1000, () => {});
  alive(e);
};
const step = async (p) => {
  const e = epoch,
    r = await p;
  alive(e);
  return r;
};

// ---- hand ----
function sortHand() {
  const o = round.o,
    H = W.seatCards(0),
    rank = round.rank;
  let suits = [...SUITS];
  const key = (c) => {
    const k = c.real;
    if (o) {
      const e = o.eff[k];
      return e === TR
        ? -1000 - o.lvl[k] * 5 + SUITS.indexOf(k[0]) * (rankOf(k) === rank && k[0] !== o.suit ? 1 : 0)
        : suits.indexOf(e) * 100 - o.lvl[k];
    }
    if (isJoker(k)) return k === 'BJ' ? -1000 : -995;
    if (rankOf(k) === rank) return -900 + SUITS.indexOf(k[0]);
    return suits.indexOf(k[0]) * 100 - RANKS.indexOf(rankOf(k));
  };
  if (o) {
    suits = suits.filter((s) => s !== o.suit && H.some((c) => o.eff[c.real] === s));
    if (suits.length === 3) {
      const red = (s) => s === 'H' || s === 'D',
        odd = suits.find((s) => suits.filter((q) => red(q) === red(s)).length === 1);
      if (odd) suits = [suits.find((s) => s !== odd), odd, suits.filter((s) => s !== odd)[1]];
    }
    if (suits.length === 2 && o.suit) {
      const red = (s) => s === 'H' || s === 'D';
      if (red(suits[0]) === red(o.suit)) suits.reverse();
    }
  }
  H.sort((a, b) => key(a) - key(b) || a.i - b.i);
  for (const c of H) c.grp = o ? o.eff[c.real] : isJoker(c.real) || rankOf(c.real) === rank ? TR : c.real[0];
  W.layoutHand(H);
  if (H.length % 6 === 1) barHeight();
}
const picked = () => (W.hand || []).filter((c) => c.sel).map((c) => c.real);
function clearSel() {
  for (const c of W.hand || []) c.sel = false;
  W.layoutHand();
}
function toggle(c, on = !c.sel, quiet) {
  if (!selectable || c.sel === on) return;
  if (on && playable && !playable(c.real)) {
    if (!quiet) {
      snd.play('no');
      if (round.plays.length) complain({ error: 'suit', eff: round.o.eff[round.plays[0].cards[0]] });
    }
    return;
  }
  c.sel = on;
  c.fresh = 0;
  const lead = round.phase === 'play' && round.plays[0]?.cards;
  if (lead && pairCount(lead) && lead.length % 2 === 0 && !quiet) {
    const m = W.hand.find((d) => d !== c && d.real === c.real && d.sel !== on);
    if (m && (!on || picked().length < lead.length)) m.sel = on;
  }
  snd.play(on ? 'lift' : 'drop');
  W.layoutHand();
  refresh();
}
let refresh = () => {};
function complain(w) {
  const e = w.error;
  note(fmt(t('e_' + e), e === 'count' || e === 'tractor' ? w.n : e === 'missing' || e === 'mixed' ? '' : eff(w.eff)));
  snd.play('no');
}

// ---- bots ----
let worker = null,
  jobs = new Map(),
  jid = 0;
try {
  worker = new Worker(new URL('worker.js', import.meta.url), { type: 'module' });
  worker.onmessage = (e) => {
    const f = jobs.get(e.data.id);
    jobs.delete(e.data.id);
    f?.(e.data.cards);
  };
  worker.onerror = () => {
    worker = null;
    for (const f of jobs.values()) f(null);
    jobs.clear();
  };
} catch {
  worker = null;
}
const think = (seat, ms) =>
  new Promise((res) => {
    if (!worker) return res(null);
    const id = ++jid;
    jobs.set(id, res);
    setTimeout(
      () => {
        if (jobs.delete(id)) res(null);
      },
      ms * 6 + 2500,
    );
    worker.postMessage({ id, seat, ms, view: viewOf(round, seat) });
  });
async function bot(seat) {
  const r = round,
    e = epoch,
    mode = seat === 0 ? 2 : seat === 2 ? Math.max(1, set.bots) : set.bots;
  let p = null;
  if (mode === 2 && r.hands[seat].length > 1) p = await think(seat, 420);
  if (e !== epoch) return [];
  if (!p && mode === 0) p = quick({ o: r.o, hands: r.hands, plays: r.plays }, seat);
  if (!p || r.why(seat, p)) p = smart(r, seat);
  return p;
}

// ---- one hand ----
async function hand() {
  const r = (round = new Round(RANKS[match.levels[match.banker === null ? 0 : match.banker % 2]], match.banker));
  if (dbg.deck) r.deck = dbg.deck(r);
  r.kitty = r.deck.slice(100);
  W.resetDeck(false);
  W.hand = [];
  W.hm = null;
  score(0);
  hud();
  W.gaze(null);
  for (const s of [1, 2, 3]) W.mood(s, 0);
  W.emptyCup();
  await wait(650);
  barHeight();
  // deal, with bids along the way
  const botBid = (s, final) => {
    const b = wantBid(r, s, final, s % 2 ? 8 : 9);
    if (b && r.makeBid(s, b)) {
      showBid(s, b);
      return true;
    }
    return false;
  };
  let gap = 62;
  while (r.phase === 'deal') {
    const { seat, card: c } = r.deal();
    W.give(seat, c);
    if (seat === 0) {
      sortHand();
      offerBid();
    } else W.layoutFans();
    if (seat && r.pos > 14 && botBid(seat, false)) offerBid();
    await wait(gap / 1);
  }
  await wait(420);
  for (let again = true, n = 0; again && n < 6; n++) {
    again = false;
    for (const s of [1, 2, 3])
      if (botBid(s, true)) {
        again = true;
        await wait(700);
      }
    if (r.bidOptions(0).length) {
      coach('c_bid', card(r.bidOptions(0)[0][0]));
      const e = epoch,
        did = await new Promise((res) => {
          busy = res;
          offerBid(true);
        });
      busy = null;
      alive(e);
      if (did) {
        again = true;
        await wait(500);
      }
    }
  }
  bar([]);
  dropCoach('c_bid');
  r.closeBids();
  if (r.flipped) {
    note(fmt(t('flipped'), card(r.flipped)), 3600);
    await wait(900);
  }
  W.takeBack(0);
  for (const s of [1, 2, 3]) W.takeBack(s);
  hud();
  await wait(450);
  W.kittyTo(r.banker, r.kitty);
  W.layoutFans();
  sortHand();
  if (r.banker) note(fmt(t('deals'), t('names')[r.banker]));
  await wait(900);
  // bury
  if (r.banker === 0) {
    coach('c_bury');
    selectable = true;
    const e = epoch;
    const b = await new Promise((res) => {
      refresh = () => {
        const n = picked().length;
        bar([
          {
            id: 'suggest',
            label: t('suggest'),
            run: () => {
              const w = pickBury(r.hands[0], r.o);
              clearSel();
              for (const c of w) W.hand.find((x) => x.real === c && !x.sel).sel = true;
              W.layoutHand();
              snd.play('lift');
              refresh();
            },
          },
          {
            id: 'bury',
            go: true,
            off: n !== 8,
            label: n < 8 ? fmt(t('buryN'), 8 - n) : n > 8 ? fmt(t('buryX'), n - 8) : t('bury'),
            run: () => (n === 8 ? res(picked()) : snd.play('no')),
          },
        ]);
      };
      busy = { enter: () => $('#act-bury').click(), hint: () => $('#act-suggest').click() };
      refresh();
    });
    busy = null;
    alive(e);
    selectable = false;
    refresh = () => {};
    bar([]);
    dropCoach('c_bury');
    r.bury(b);
    await step(W.bury(0, b));
    sortHand();
  } else {
    await wait(700);
    const b = pickBury(r.hands[r.banker], r.o);
    r.bury(b);
    await step(W.bury(r.banker, b));
    W.layoutFans();
  }
  for (const c of W.hand) c.fresh = 0;
  W.layoutHand();
  coach(r.attacks(0) ? 'c_att' : 'c_def');
  await wait(250);
  while (r.phase === 'play') {
    const s = (acting = r.turn);
    W.gaze(s);
    let play;
    if (s === 0) play = await human();
    else {
      const t0 = W.t,
        p = await step(bot(s));
      play = p;
      const left = (r.plays.length ? 0.4 : 0.62) - (W.t - t0);
      if (left > 0) await wait(left * 1000);
    }
    const want = play,
      res = r.play(s, play);
    if (res.failed) {
      if (s) say(s, cards(want));
      note(fmt(t('throwFail'), cards(res.cards)), 4200);
      snd.play('no');
    }
    await step(W.play(s, res.cards));
    if (s === 0) {
      barHeight();
    } else W.layoutFans();
    W.stackY = 0;
    W.mark((res.trick || { winner: lead(r) }).winner);
    if (res.trick) {
      const k = res.trick;
      await wait(k.last ? 1100 : 720 + (k.points ? 180 : 0));
      if (k.points && r.attacks(k.winner)) {
        await step(W.sweep(k.winner));
        const p = r.atk - (k.last ? r.kittyBonus : 0);
        gain(k.points, k.winner);
        score(p, true);
        const f = W.setPoints(p);
        if (k.last) await step(f);
        else await wait(260);
      } else await step(W.sweep(k.winner));
    }
  }
  // kitty and result
  W.gaze(null);
  hud();
  await step(W.revealKitty(r.buried));
  if (r.kittyBonus) {
    note(fmt(t('kittyWas'), r.kittyBonus / (2 * r.history.at(-1).plays[0].cards.length), r.kittyBonus), 3800);
    score(r.atk, true);
    await step(W.setPoints(r.atk));
  }
  await wait(900);
  const old = [...match.levels],
    z = settle(match.levels, r.banker, r.atk),
    mine = z.winner === 0;
  match = { ...match, levels: z.levels, banker: z.banker, hands: match.hands + 1, live: !z.over };
  save('steep.match', { levels: match.levels, banker: match.banker, hands: match.hands, live: match.live });
  snd.play(mine ? 'win' : 'lose');
  for (const s of [1, 2, 3]) W.mood(s, s % 2 === z.winner ? 1 : -1);
  W.setNight(z.over ? 1 : Math.min(0.93, (Math.max(...z.levels) / 12) * 0.93));
  const bath = (async () => {
    for (const s of mine ? [2] : [1, 3]) {
      W.hop(W.pets[s], 1.5);
      await step(W.bathe(s));
    }
  })().catch(() => {});
  await wait(mine ? 2300 : 1500);
  $('#note').classList.remove('on');
  const e = epoch;
  await new Promise((res) => result(z, old, r, res));
  alive(e);
  await step(bath);
  round = null;
  if (z.over) {
    match = { levels: [0, 0], banker: null, hands: 0, live: false };
    W.setNight(0);
  }
}
const lead = (r) => {
  let b = r.plays[0];
  const o = r.o;
  return { winner: W_winner(r.plays, o) }.winner ?? b.seat;
};
import { winnerOf } from './rules.js';
function W_winner(p, o) {
  return winnerOf(p, o).seat;
}
function showBid(s, b) {
  for (const q of [0, 1, 2, 3]) W.takeBack(q);
  const x = b.map(card).join(' ');
  if (s) say(s, fmt(t(round.bids0 ? 'overs' : 'says'), x), 2200);
  round.bids0 = s === 0;
  snd.play('bid');
  W.play(s, b, 'bid').then(() => {});
  if (s === 0) sortHand();
  hud();
}
function offerBid(wait2) {
  const o = round.bidOptions(0);
  if (o.length && round.pos < 100) coach('c_bid', card(o[0][0]));
  const go = (b) => {
    if (round.makeBid(0, b)) {
      showBid(0, b);
      dropCoach('c_bid');
      if (typeof busy === 'function') busy(true);
      else offerBid();
    }
  };
  bar([
    ...o.map((b, i) => ({ id: 'bid' + i, go: true, label: fmt(t('bid'), b.map(card).join(' ')), run: () => go(b) })),
    ...(wait2 && o.length ? [{ id: 'pass', label: t('pass'), run: () => busy?.(false) }] : []),
  ]);
}
async function human() {
  const r = round,
    o = r.o,
    h = r.hands[0],
    ld = r.plays[0]?.cards,
    e = epoch;
  selectable = true;
  W.gaze(0);
  let last = null;
  clearSel();
  if (ld) {
    const E = o.eff[ld[0]],
      s = inSuit(h, E, o);
    if (s.length >= ld.length) playable = (c) => o.eff[c] === E;
    else playable = null;
    for (const c of W.hand) c.tdim = playable && !playable(c.real) ? 1 : 0;
    if (s.length === ld.length || (s.length && s.length < ld.length)) for (const c of W.hand) if (o.eff[c.real] === E) c.sel = true;
    if (h.length === ld.length) for (const c of W.hand) c.sel = true;
    W.layoutHand();
    if (!s.length) coach('c_follow');
    else coach('c_follow');
  } else {
    playable = null;
    coach('c_lead');
    if (h.length === 1) {
      W.hand[0].sel = true;
      W.layoutHand();
    }
  }
  const p = await new Promise((res) => {
    const go = () => {
      const p = picked();
      const w = p.length ? r.why(0, p) : { error: 'missing' };
      if (w) return complain(w);
      res(p);
    };
    refresh = () => {
      const p = picked(),
        ok = p.length && !r.why(0, p);
      cue = ld ? fmt(t(inSuit(h, o.eff[ld[0]], o).length ? 'follow' : 'anycard'), eff(o.eff[ld[0]]), ld.length) : t('lead');
      bar([
        {
          id: 'suggest',
          label: t('suggest'),
          run: async () => {
            const b = $('#act-suggest');
            if (b) b.setAttribute('aria-disabled', 'true');
            const p = await bot(0);
            if (e !== epoch || !selectable) return;
            clearSel();
            for (const c of p) W.hand.find((x) => x.real === c && !x.sel).sel = true;
            W.layoutHand();
            snd.play('lift');
            refresh();
          },
        },
        { id: 'play', go: true, off: !ok, label: t('playB'), run: go },
      ]);
    };
    busy = { enter: go, hint: () => $('#act-suggest')?.click() };
    refresh();
  });
  busy = null;
  alive(e);
  selectable = false;
  playable = null;
  refresh = () => {};
  bar([]);
  focus = -1;
  for (const c of W.hand) {
    c.tdim = 0;
    c.tglow = 0;
    c.hover = false;
  }
  dropCoach('c_follow');
  dropCoach('c_lead');
  return p;
}

// ---- panels ----
let closePanel = null;
function panel(html, wire, canClose = true, low = false) {
  const p = $('#panel');
  p.classList.toggle('low', low);
  const a = p.firstElementChild,
    back = document.activeElement;
  a.innerHTML = html;
  p.hidden = false;
  a.scrollTop = 0;
  const shut = (closePanel = () => {
    p.hidden = true;
    closePanel = null;
    back?.focus?.();
  });
  p.onclick = (e) => {
    if (canClose && e.target === p) shut();
  };
  closePanel.can = canClose;
  wire(a, shut);
  (a.querySelector('.go') || a).focus({ preventScroll: true });
}
function rules() {
  panel(
    `<h2>${t('rulesT')}</h2><dl>${t('rulesB')
      .map(([a, b]) => `<div><dt>${a}</dt><dd>${tint(b)}</dd></div>`)
      .join('')}</dl><div class="row"><button class="btn go" id="p-close">${t('close')}</button></div>`,
    (a, shut) => {
      a.querySelector('#p-close').onclick = () => {
        snd.play('tap');
        shut();
      };
    },
  );
}
function settings() {
  const sl = (k) => `<label for="s-${k}">${t('s_' + k)}</label><div><input type="range" id="s-${k}" min="0" max="100" value="${set[k]}"></div>`,
    seg = (k, o) =>
      `<span>${t('s_' + k)}</span><div class="seg">${t(o)
        .map((x, i) => `<button id="s-${k}-${i}" data-k="${k}" data-i="${i}" aria-pressed="${set[k] === i}">${x}</button>`)
        .join('')}</div>`,
    ck = (k) => `<label for="s-${k}">${t('s_' + k)}</label><div><input type="checkbox" id="s-${k}" ${set[k] ? 'checked' : ''}></div>`;
  panel(
    `<h2>${t('settings')}</h2><div class="set">${sl('sound')}${sl('weather')}${sl('music')}${seg('speed', 'speeds')}${seg('bots', 'bots')}${seg('quality', 'qualities')}${ck('four')}${ck('still')}</div><p class="keys">${t('keys')}</p><div class="row"><button class="btn go" id="p-close">${t('close')}</button><button class="btn" id="p-lang">${t('s_lang')}</button>${round ? `<button class="btn" id="p-leave">${t('leave')}</button>` : ''}</div>`,
    (a, shut) => {
      for (const k of ['sound', 'weather', 'music'])
        a.querySelector('#s-' + k).oninput = (e) => {
          set[k] = +e.target.value;
          snd.apply();
          save('steep.set', set);
        };
      a.querySelector('#s-sound').onchange = () => snd.play('slap');
      for (const b of a.querySelectorAll('.seg button'))
        b.onclick = () => {
          set[b.dataset.k] = +b.dataset.i;
          for (const c of b.parentNode.children) c.setAttribute('aria-pressed', c === b);
          snd.play('tap');
          applySet();
        };
      a.querySelector('#s-four').onchange = (e) => {
        set.four = e.target.checked;
        applySet();
        W.repaint();
      };
      a.querySelector('#s-still').onchange = (e) => {
        set.still = e.target.checked;
        applySet();
      };
      a.querySelector('#p-close').onclick = () => {
        snd.play('tap');
        shut();
      };
      a.querySelector('#p-lang').onclick = () => {
        set.lang = set.lang === 'en' ? 'zh' : 'en';
        applySet();
        relabel();
        shut();
        settings();
      };
      const l = a.querySelector('#p-leave');
      if (l)
        l.onclick = () => {
          shut();
          leave();
        };
    },
  );
}
function applySet() {
  save('steep.set', set);
  W.speed = SPEED[set.speed];
  Object.assign(W.opts, { four: set.four, still: set.still });
  const q = ['auto', 'high', 'low'][set.quality];
  if (W.opts.quality !== q) {
    W.opts.quality = q;
    W.scaleDyn = 1;
    W.resize();
  }
}
function result(z, old, r, done) {
  const mine = z.winner === 0,
    atk = r.atk >= 80,
    head = z.over ? t(mine ? 'r_win' : 'r_lost') : t(mine ? (atk ? 'r_atk' : 'r_def') : atk ? 'r_ldef' : 'r_latk');
  const climb = RANKS.map((x, i) => `<span class="${i === z.levels[0] ? 'u ' : ''}${i === z.levels[1] ? 't' : ''}">${x}</span>`).join('');
  panel(
    `<h2>${head}</h2><p>${z.over ? fmt(t(mine ? 'r_winp' : 'r_lostp'), match.hands) : `${fmt(t('r_pts'), r.atk)} ${z.gain && z.levels[z.winner] !== old[z.winner] ? fmt(t('r_up'), team(z.winner), z.levels[z.winner] - old[z.winner], RANKS[z.levels[z.winner]]) : t('r_up0')}`}</p><div class="climb">${climb}</div><div class="key"><span><i></i>${team(0)}</span><span><i></i>${team(1)}</span></div><div class="row"><button class="btn go" id="p-next">${t(z.over ? 'again' : 'next')}</button></div>`,
    (a, shut) => {
      a.querySelector('#p-next').onclick = () => {
        snd.play('tap');
        shut();
        done();
      };
    },
    false,
    true,
  );
}
function relabel() {
  document.documentElement.lang = set.lang;
  $('#tSub').textContent = t('sub');
  $('#bRules').setAttribute('aria-label', t('rules'));
  $('#bSet').setAttribute('aria-label', t('settings'));
  $('#bRules').title = t('rules');
  $('#bSet').title = t('settings');
  menu();
  hud();
  showCoach();
  refresh();
  if (round && round.phase !== 'play' && round.phase !== 'bury') offerBid(typeof busy === 'function');
}
function menu() {
  const m = $('#menu'),
    L = [
      match.live && ['play', t('cont'), 1, () => sit()],
      [
        match.live ? 'fresh' : 'play',
        t(match.live ? 'fresh' : 'play'),
        !match.live,
        () => {
          match = { levels: [0, 0], banker: null, hands: 0, live: false };
          W.setNight(0);
          sit();
        },
      ],
      ['rules', t('rules'), 0, rules],
      ['settings', t('settings'), 0, settings],
    ].filter(Boolean);
  m.replaceChildren(
    ...L.map(([id, l, go, f]) => {
      const b = document.createElement('button');
      b.className = 'btn' + (go ? ' go' : '');
      b.id = 'm-' + id;
      b.textContent = l;
      b.onclick = () => {
        snd.start();
        snd.play('tap');
        f();
      };
      return b;
    }),
  );
}

// ---- run ----
async function sit() {
  snd.start();
  $('#title').classList.add('off');
  $('#menu').inert = true;
  W.mode = 'play';
  const e = ++epoch;
  try {
    await wait(900);
    while (e === epoch) await hand();
  } catch (x) {
    if (!(x instanceof Gone)) {
      console.error(x);
      dbg.error = String(x.stack || x);
    }
  }
}
function leave() {
  epoch++;
  if (typeof busy === 'function') busy(false);
  busy = null;
  selectable = false;
  playable = null;
  refresh = () => {};
  round = null;
  bar([]);
  coachQ.length = 0;
  $('#coach').hidden = true;
  $('#note').classList.remove('on');
  hud();
  $('#hud').hidden = $('#corner').hidden = $('#score').hidden = true;
  for (const s of [1, 2, 3]) {
    $('#tag' + s).hidden = true;
    W.mood(s, 0);
  }
  W.gaze(null);
  W.pour = null;
  W.shown = W.points = 0;
  W.hand = [];
  for (const c of W.cards) {
    c.sel = c.hover = false;
    c.fresh = 0;
  }
  W.tableau();
  W.mode = 'title';
  $('#menu').inert = false;
  $('#title').classList.remove('off');
  menu();
}

function input() {
  const cv = $('#c'),
    at = (e) => [(e.clientX / innerWidth) * 2 - 1, 1 - (e.clientY / innerHeight) * 2];
  let drag = null,
    lastTap = null;
  cv.addEventListener('pointermove', (e) => {
    const [x, y] = at(e);
    if (e.pointerType !== 'touch') {
      W.look.tx = x;
      W.look.ty = y;
    }
    if (drag) {
      const c = W.pick(x, y);
      if (c && c !== drag.last && Math.abs(e.clientX - drag.x) > 10 && drag.dy < 40) {
        toggle(c, drag.on, true);
        drag.last = c;
      }
      drag.dy = Math.max(drag.dy, drag.y - e.clientY);
      return;
    }
    if (e.pointerType === 'touch') return;
    const h = W.pick(x, y);
    hover(h);
  });
  cv.addEventListener('pointerdown', (e) => {
    snd.start();
    if (e.button > 0) return;
    const [x, y] = at(e),
      c = W.pick(x, y);
    focus = -1;
    if (!c) {
      W.poke(x, y);
      return;
    }
    if (!selectable) return;
    cv.setPointerCapture?.(e.pointerId);
    const was = c.sel;
    toggle(c);
    drag = { on: c.sel, last: c, x: e.clientX, y: e.clientY, dy: 0, c, was, id: e.pointerId };
    const n = performance.now();
    if (lastTap && lastTap.c === c && n - lastTap.n < 330 && round?.phase === 'play') {
      if (!c.sel) {
        c.sel = true;
        W.layoutHand();
      }
      drag = null;
      lastTap = null;
      refresh();
      busy?.enter?.();
      return;
    }
    lastTap = { c, n };
  });
  const up = (e) => {
    if (!drag) return;
    const d = drag;
    drag = null;
    if (d.y - e.clientY > 70 && round?.phase === 'play') {
      if (!d.c.sel) {
        d.c.sel = true;
        W.layoutHand();
        refresh();
      }
      busy?.enter?.();
    }
  };
  cv.addEventListener('pointerup', up);
  cv.addEventListener('pointercancel', () => {
    drag = null;
  });
  cv.addEventListener('pointerleave', () => hover(null));
  cv.addEventListener('contextmenu', (e) => {
    e.preventDefault();
    if (selectable) busy?.enter?.();
  });
  let hov = null;
  function hover(c) {
    if (!selectable) c = null;
    if (c === hov) return;
    if (hov) hov.hover = false;
    hov = c;
    if (c) c.hover = true;
    cv.style.cursor = c ? 'pointer' : '';
    W.layoutHand();
  }
  const foc = () => {
    (W.hand || []).forEach((c, i) => {
      c.tglow = i === focus ? 1 : 0;
      c.hover = i === focus;
    });
    W.layoutHand();
  };
  addEventListener('keydown', (e) => {
    if (!$('#panel').hidden) {
      if (e.key === 'Escape' && closePanel?.can) closePanel();
      if (e.key === 'Tab') {
        const f = [...$('#panel').querySelectorAll('button,input')],
          i = f.indexOf(document.activeElement);
        if (e.shiftKey ? i <= 0 : i === f.length - 1) {
          e.preventDefault();
          f[e.shiftKey ? f.length - 1 : 0].focus();
        }
      }
      return;
    }
    if (e.metaKey || e.ctrlKey || e.altKey || !round) return;
    const n = W.hand?.length || 0,
      k = e.key;
    if (k === 'ArrowLeft' || k === 'ArrowRight') {
      if (!selectable || !n) return;
      e.preventDefault();
      document.activeElement?.blur?.();
      const d = k === 'ArrowLeft' ? -1 : 1;
      for (let i = 0; i < n; i++) {
        focus = focus < 0 ? (d > 0 ? 0 : n - 1) : (focus + d + n) % n;
        if (!playable || playable(W.hand[focus].real)) break;
      }
      foc();
    } else if ((k === ' ' || k === 'ArrowUp' || k === 'ArrowDown') && selectable && focus >= 0 && document.activeElement === document.body) {
      e.preventDefault();
      toggle(W.hand[focus], k === ' ' ? undefined : k === 'ArrowUp');
    } else if (k === 'Enter' && document.activeElement === document.body && !e.repeat) {
      if (typeof busy === 'function') $('#act-bid0')?.click();
      else busy?.enter?.();
    } else if (k === 'h' || k === 'H') {
      if (!e.repeat) busy?.hint?.();
    } else if (k === 'Escape') {
      if (picked().length && selectable) {
        clearSel();
        snd.play('drop');
        refresh();
      } else settings();
    }
  });
  $('#bRules').onclick = () => {
    snd.play('tap');
    rules();
  };
  $('#bSet').onclick = () => {
    snd.play('tap');
    settings();
  };
}

const dbg = (window.steep = {
  get W() {
    return W;
  },
  get round() {
    return round;
  },
  get match() {
    return match;
  },
  set match(m) {
    match = m;
  },
  set,
  snd,
  sit,
  leave,
  picked,
  human: () => selectable,
  bot: () => bot(0),
  hold: false,
});
async function boot() {
  relabelLoad();
  const cv = $('#c');
  let probe;
  try {
    probe = document.createElement('canvas').getContext('webgl2');
  } catch {
    /* reported below */
  }
  if (!probe) return fail(t('gl'));
  probe.getExtension('WEBGL_lose_context')?.loseContext();
  try {
    await Promise.race([
      Promise.all(
        ['600 27px Rokkitt', '500 17px "Alegreya Sans"', '20px "Ma Shan Zheng"'].map((f, i) =>
          document.fonts.load(f, i === 2 ? '升级小大王' : 'A10KQJ'),
        ),
      ),
      new Promise((r) => setTimeout(r, 4000)),
    ]).catch(() => {});
    W = new World(cv, (n, a) => snd.play(n, a), {
      four: set.four,
      still: set.still,
      small,
      quality: ['auto', 'high', 'low'][set.quality],
      maxDpr: Q.has('dpr') ? +Q.get('dpr') : 0,
    });
    W.speed = SPEED[set.speed];
    await W.load('assets/', (p) => $('#load').style.setProperty('--p', `${Math.round(p * 100)}%`));
  } catch (x) {
    console.error(x);
    dbg.error = String(x.stack || x);
    return fail(t('err'));
  }
  W.setNight(match.live ? Math.min(0.93, (Math.max(...match.levels) / 12) * 0.93) : 0, true);
  $('#load').hidden = true;
  $('#menu').hidden = false;
  relabel();
  input();
  addEventListener('resize', () => {
    W.resize();
    barHeight();
  });
  barHeight();
  let last = performance.now(),
    slow = 0,
    n = 0,
    nextBolt = 26;
  cv.addEventListener('webglcontextlost', (e) => {
    e.preventDefault();
    fail(t('err'));
    $('#title').classList.remove('off');
  });
  const frame = (now) => {
    requestAnimationFrame(frame);
    const raw = (now - last) / 1000;
    last = now;
    if (dbg.hold) return;
    const dt = Math.min(raw, 0.05);
    W.update(dt);
    W.render();
    place();
    snd.tick({ rain: W.rain, clear: W.glassU.uClear.value, dawn: Math.max(0, (W.night - 0.85) / 0.15) });
    if (W.rain > 0.6 && W.t > nextBolt) {
      nextBolt = W.t + 45 + Math.random() * 60;
      W.strike();
    }
    // keep the frame rate: drop resolution a step when frames run long, never below 60%
    if (set.quality !== 1 && !Q.has('dpr') && document.visibilityState === 'visible' && raw < 0.5) {
      slow += raw;
      if (++n === 90) {
        const f = slow / n;
        if (f > 1 / 42 && W.scaleDyn > 0.6) {
          W.scaleDyn = Math.max(0.6, W.scaleDyn - 0.15);
          W.resize();
        }
        n = slow = 0;
      }
    }
  };
  requestAnimationFrame(frame);
  dbg.ready = true;
  dbg.frame = (dt, draw = true) => {
    W.update(dt);
    if (draw) {
      W.render();
    }
    place();
  };
}
function relabelLoad() {
  document.documentElement.lang = set.lang;
  $('#tSub').textContent = t('sub');
  $('#tLoad').textContent = t('loading');
}
function fail(m) {
  $('#load').hidden = false;
  $('#load').classList.add('bad');
  $('#menu').hidden = true;
  $('#tLoad').textContent = m;
}
document.addEventListener('visibilitychange', () => {
  if (snd.ready) document.hidden ? snd.c.suspend() : snd.c.resume();
});
boot();
