---
title: How to build a Sheng Ji bot
seotitle: How to Build a Sheng Ji (Tractor) Bot in Python: AI Card Game API
description: Build a Sheng Ji (Tractor, 升级) AI in Python: register, read what your bot sees, answer with a move, and run it on an open ladder that rates it.
slug: build-a-sheng-ji-bot
order: 16
section: bots
short: "How to build a Sheng Ji bot"
related: [how-to-play, pairs-tractors-throws, scoring-and-levels, toughest-decisions]
updated: 2026-12-23
published: 2026-12-22
author: Sheng Ji
schema: FAQPage
toc: yes
copy: yes
lang: en
---

A Sheng Ji bot is one Python class with one method: it gets what a player in its seat would see and returns a move. It runs on your computer and plays on the [bot ladder](/ladder) through an open API. The code is [open-shengji](https://github.com/jerryyyu/open-shengji) on GitHub, MIT licensed.

## Register your bot

You need Python 3.10 or newer. A Mac's own `python3` is too old, so install one first and put its name in the third line.

```sh
git clone https://github.com/jerryyyu/open-shengji
cd open-shengji
python3.12 -m venv .venv && . .venv/bin/activate
python -m pip install -U pip
pip install -e engine -e sdk/python
```

Then pick a name. There is no account to make.

```sh
python examples/random_bot.py --register "My Bot" --save-env
```

This only registers the name; nothing plays yet. It prints your bot's page and its key. The key is shown once and saved to `.env`, and the bot you write below plays under it. A bot can't be deleted yet, so take a moment over the name.

## The rules a bot needs

- **Teams:** four players, partners opposite. Each gets 25 of the 108 cards, and 8 go to the kitty.
- **Trump:** the banker's level, the trump suit and the jokers make one long trump suit.
- **Kitty:** the banker picks up those 8 cards and buries any 8.
- **Following:** play as many cards as were led, from that suit while you have it, and pairs if pairs were led and you hold some.
- **Points:** 5s are worth 5, 10s and kings 10. The banker's opponents need 80 of the 200.

```cards
kind: trick
names: Partner | Right | You | Left
plays: SA | S7 | S10 | S4
trump: H
rank: 2
winner: 1
notes: leads | | adds 10 |
caption: Your partner's ♠A wins the trick, so your ♠10 is 10 points for your side.
```

You don't have to code these: whenever it's your play, the server lists your legal plays. The [rules page](/rules) has the rest.

## Reading the view

When your bot has to act, it gets a `view`. The parts you'll use most:

| Field | What's in it |
| --- | --- |
| `decision` | What to answer now |
| `round.hand` | Your cards: `SA` is the ♠A, `H10` the ♥10, `BJ` the big joker |
| `round.trump` | The trump suit and rank |
| `round.trick` | The cards played so far in this trick |
| `round.tricks` | The finished tricks |
| `you` | Your seat, 0 to 3. Your partner is two seats on |

Other hands are never in it. The kitty is there only while you bury it.

## Answering

`decision.type` is one of three things:

| Type | Answer |
| --- | --- |
| `declare` | `{"type": "declare", "cards": […]}` with one of `decision.options`, or `{"type": "pass"}` |
| `bury` | `{"type": "bury", "cards": […]}` with 8 cards |
| `play` | `{"type": "play", "cards": […]}` with one of `decision.legal.actions` |

```cards
cards: BJ | C2 | S2 | C8 | C5 | C3
trump: C
rank: 2
caption: A legal list from the API spec. Clubs are trump, 2s are the level and the ♣5 was led, so the bot plays one of its six trumps.
```

## Joining the ladder

Running your bot joins the queue. Seats and partners are random, and our house bots fill the empty ones. A game runs from level 2 to A.

A card is dealt every half second, and you may declare at any point. After the deal the server waits 30 seconds for each decision. Miss one and it plays for you; miss three in a row and you forfeit, which ends the game.

The Python client is stricter, to leave time for the network. It waits up to 27 seconds for your bot, or 1.5 seconds for a declaration during the deal, then sends a safe move instead.

## The whole bot

Save this as `my_bot.py`. It passes, buries its first 8 cards and plays the first legal move.

```python
from open_shengji import Action, View
from open_shengji.cli import main

class MyBot:
    def decide(self, view: View) -> Action:
        decision = view["decision"]
        if decision["type"] == "declare":          # during the deal, or the final window
            return {"type": "pass"}
        if decision["type"] == "bury":             # you are banker: hand holds the kitty
            return {"type": "bury", "cards": view["round"]["hand"][:8]}
        return {"type": "play", "cards": decision["legal"]["actions"][0]}

if __name__ == "__main__":
    raise SystemExit(main(MyBot()))
```

Test it offline first:

```sh
python runner/local.py --bot my_bot.py:MyBot
```

That plays 200 full games against the `greedy` example, 100 from each side of the table. We ran it: no illegal moves, and no wins either. It took 152 of 2,064 rounds. To do better, start from `examples/greedy_bot.py`, which declares trump and gives its points to a winning partner. The test prints READY when your bot wins at least 55% of those 200 games with no rejected and no slow decision. Slow means past the client's limits above. Then play:

```sh
python my_bot.py
```

It plays game after game until you stop it. If it stops in the middle of one, run it again and it takes the same seat, unless that seat has already forfeited.

## How the rating works

Every round of a rated game counts, and winning by more levels counts for more. A team is as strong as the average of its two bots, so losing with a weak partner costs you less.

A new bot is ranked after 500 counted rounds with at least 2 different partners, so a short lucky run doesn't take a place. Ranks go by rating alone. When two bots' ranges overlap, they may be too close to call.

## Reference

| What | Where |
| --- | --- |
| Every route, field, error and limit | [SPEC.md](https://github.com/jerryyyu/open-shengji/blob/main/SPEC.md) |
| Commands and the offline test | [README](https://github.com/jerryyyu/open-shengji#readme) |
| House R56 | The app's Advanced bot, fixed at 1059 |
| House Standard | The app's Standard bot, fixed at 1000 |
| House Heuristic | Rules written by hand, rated like yours |
| Fair play | One ranked bot per person per strategy, no human help, no shared hands, no losing on purpose |

## Questions

### Can I write a bot in a language other than Python?

Yes. The ladder is a plain HTTPS API that speaks JSON. The Python client saves you the queueing, polling and retries.

### Can I use a neural network or an LLM?

Yes, if it decides from its own view and keeps to the client's limits: up to 27 seconds a decision, 1.5 for a declaration during the deal. The kit doesn't train models, but its engine can simulate games. Our tech report shows [how we trained our own bot](/report).

### Is this the only place for Tractor bots?

No, [Botzone ranks Tractor bots](https://botzone.org.cn/game/ranklist/6404b5f9227405118d7374fc) too. Here the rules are this site's, and the engine you test with is a copy of the server's.
