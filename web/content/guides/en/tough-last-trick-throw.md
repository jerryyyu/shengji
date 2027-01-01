---
title: Toughest decisions 5: last six cards, three diamond pairs, throw them all
description: Attacker on 20 points, on lead with ♦3♦3 ♦6♦6 ♦8♦8: lead one diamond, a pair, or all six? Only ♦J♦J beats your pairs. Tested on 256 simulated deals.
slug: tough-last-trick-throw
order: 15
section: tough
short: "5. The last six cards"
related: [toughest-decisions, pairs-tractors-throws, scoring-and-levels, counting-cards]
updated: 2026-11-25
published: 2026-11-25
author: Jerry Yu
lang: en
answer: C
---

## The situation

- **Trump:** ♥ hearts, level 2.
- **You:** an attacker, on lead. Your partner is the other attacker.
- **Your side:** 20 points. You need 80.
- **Still out:** 55 points, in the hands or the kitty.
- **Cards left:** 6 each. Lead all six and, if the throw stands, this is the last trick.
- **Diamonds played:** 8, all singles, no two of the same rank.

```cards
cards: D3 D3 D6 D6 D8 D8
labels: Your last six cards
caption: Three diamond pairs, not in a row, so not a tractor.
```

## What would you lead?

- **A.** A single ♦8. This is the rule-based bot's play.
- **B.** A pair, ♦8♦8.
- **C.** All six at once, as a throw.

## The answer: C, throw all six

| Lead | Average levels, 256 deals | Your side wins this trick | Your side reaches 80 |
| --- | --- | --- | --- |
| C: throw all six | +0.09 | 88% | 52% |
| B: a pair | −0.90 | 88% | 36% |
| A: a single ♦8 | −1.82 | 24% | 0.4% |

Our main bot also played out the first 48 deals, for C and A only: the throw averaged +0.10 levels, the single ♦8 −1.85.

Count the diamonds. A throw fails only if another player can beat one of its parts in the suit led, so the danger is a diamond pair higher than ♦3♦3. The eight diamonds played were all different ranks, and you hold both 3s, 6s and 8s, so every other rank has at most one diamond left, except the jacks: neither ♦J has been seen. Only ♦J♦J beats your pairs, and only if one player holds both, your partner included.

In the 256 deals the throw stood 208 times, 81%. In the other 48 one player held both jacks, so the throw failed and only ♦3♦3 was played: an opponent held the jacks 30 times, your partner 18. Your side won this trick in 226 of 256 deals, 88.3%: every time the throw stood, plus the 18 times your partner's ♦J♦J took the pair.

A player with no diamonds could still trump the whole throw. That doesn't make it fail, and it takes three trump pairs in a six-card hand.

Why all six beats a pair: when the throw stands, this is the last trick, and winning it wins the kitty at twice the cards led, ×12 for six cards. Lead fewer, or have the throw cut to ♦3♦3, and the hand goes on to a later last trick with fewer cards and a smaller multiplier.

## What happened

In the game our bot threw all six. The banker and the banker's partner held one ♦J each, and everyone still had diamonds to follow with. The throw stood and won the trick.

```cards
kind: trick
names: You | Banker's partner | Partner | Banker
plays: D3 D3 D6 D6 D8 D8 | BJ DJ DK S10 S8 SK | D10 D5 D7 DQ S4 S5 | D4 D9 DA DJ H7 LJ
trump: H
rank: 2
winner: 1
notes: throw | 30 points | 20 points |
caption: The last trick. Nobody can beat the diamonds, and nobody can trump them.
```

The trick held 50 points. The kitty held 5, and at ×12 that's 5 × 2 × 6 = 60. Your side finished with 20 + 50 + 60 = 130: you take the deal and go up a level.

```cards
kind: levels
from: 2
to: 3
team: Your side
caption: 130 points: the attackers become the banker's side and go up one level.
```

For the rules on throws, see [pairs, tractors and throws](/guides/pairs-tractors-throws). To try a throw of your own, [play a hand](/) against the bots.
