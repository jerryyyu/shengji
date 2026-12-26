"""Record full rounds from the Python engine, with random selections and their verdicts, for test/rules.mjs."""
import json, random, sys
sys.path.insert(0, sys.argv[1])
from shengji.engine.game import Game
from shengji.engine.legal import IllegalPlay, validate_follow, validate_lead, suit_cards
from shengji.engine.cards import RANKS
from shengji.ai.smart import SmartBot

rng = random.Random(7); out = []
for g in range(int(sys.argv[2])):
    game = Game(random.Random(g), start_level=RANKS[g % 13]); game.banker = None if g % 3 else g % 4
    r = game.start_round(); bot = SmartBot(); rec = dict(deck=list(r.deck), rank=r.trump_rank, banker=r.banker, bids=[], plays=[], probes=[])
    while r.phase == "deal":
        s, i, c = r.deal_next(); b = bot.decide_declare(r, s)
        if b: r.declare(s, b); rec["bids"].append([i, s, b])
    r.finalize_declare(); rec["trump"] = r.trump_suit
    bury = bot.decide_bury(r, r.banker) if g % 2 else rng.sample(r.hands[r.banker], 8)
    r.bury(r.banker, bury); rec["bury"] = bury; rec["b2"] = r.banker
    while r.phase == "play":
        s = r.turn; h = r.hands[s]; lead = r.trick.plays[0].cards if r.trick.plays else None
        others = [r.hands[x] for x in range(4) if x != s]; legal = []
        for _ in range(12):
            n = len(lead) if lead else rng.choice([1, 2, 2, 3, 4, 5, 6])
            if n > len(h): continue
            pool = suit_cards(h, r.ordering.eff_suit(rng.choice(h) if not lead else lead[0]), r.ordering)
            p = rng.sample(pool, n) if len(pool) >= n and rng.random() < .8 else rng.sample(h, n)
            try:
                if lead: validate_follow(p, h, lead, r.ordering); v = 1
                else: v = sorted(validate_lead(p, h, others, r.ordering)[0])
                legal.append(p)
            except IllegalPlay: v = 0
            rec["probes"].append([len(rec["plays"]), p, v])
        p = rng.choice(legal) if legal and rng.random() < .5 else bot.decide_play(r, s)
        r.play(s, list(p)); rec["plays"].append([s, p])
    rec["winners"] = [[t.winner, t.points, [q.cards for q in t.plays]] for t in r.history]; rec["atk"] = r.attacker_points; rec["kb"] = r.kitty_bonus
    lv = list(game.level_idx); res = game.finish_round()
    rec["settle"] = [lv, res.winner_team, res.level_change, res.next_banker, list(game.level_idx) if not res.game_over else lv, res.game_over]
    out.append(rec)
json.dump(out, open(sys.argv[3], "w"))
