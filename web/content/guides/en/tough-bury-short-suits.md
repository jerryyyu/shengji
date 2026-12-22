---
title: Toughest decisions 1: bury your short suits, even with points in them
description: Banker, 33 cards, no trump suit: bury 20 points to empty your short suits, or no points? On 256 simulated deals the short-suit bury won by 0.6 levels a hand.
slug: tough-bury-short-suits
order: 11
section: tough
short: "1. The banker's bury"
related: [toughest-decisions, burying-the-kitty, counting-cards, scoring-and-levels]
updated: 2026-11-25
published: 2026-11-25
author: Jerry Yu
lang: en
answer: A
---

## The situation

- **Hand:** the first of the game, level 2.
- **Trump:** no trump suit. You declared with the pair of big jokers, so the trumps are the four jokers and the eight 2s.
- **You:** the banker. You've picked up the kitty and hold 33 cards. Eight go back.
- **Your trumps:** 8 of the 12. Both big jokers, a little joker and five 2s.

```cards
cards: BJ BJ LJ H2 S2 C2 D2 D2 | HA HK HQ H9 H8 H7 H6 H4 H3
labels: Trumps (8) | Hearts (9)
caption: Your trumps and hearts.
```

```cards
cards: CA CQ C10 C7 C6 C4 C4 | D10 D8 D6 D5 | SJ S9 S8 S5 S3
labels: Clubs (7) | Diamonds (4) | Spades (5)
caption: Your clubs, diamonds and spades, for 33 cards in all. Diamonds and spades are the short suits.
```

## What would you bury?

- **A.** ♦10 ♦8 ♦6 ♦5 ♠9 ♠8 ♠5 ♠3: all four diamonds and four of the five spades. That puts 20 points in the kitty.
- **B.** ♣6 ♦8 ♦6 ♥6 ♥4 ♥3 ♠8 ♠3: a few low cards from every suit, and no points.

B is what the site's rule-based bot buried. A is our bot's choice.

## The answer: A, empty the short suits

| Bury | Points buried | Average levels, 256 deals | Attackers reach 80 | Attackers win the last trick |
| --- | --- | --- | --- | --- |
| A: diamonds and spades | 20 | +0.98 | 14% | 2.0% |
| B: no points | 0 | +0.38 | 57% | 0.8% |

A came out 0.60 levels ahead. Our main bot, playing out the first 12 deals for each bury, agreed: A averaged +0.92 levels, B +0.33.

```cards
cards: D10 D8 D6 D5 S9 S8 S5 S3 | C6 D8 D6 H6 H4 H3 S8 S3
labels: A: 20 points | B: no points
marks: good | bad
caption: A leaves you hearts and clubs whole, one ♠J and no plain diamonds. B leaves two diamonds, three spades and a broken heart suit.
```

The two ♦2s stay, but they're trumps, so after A your only side cards are nine hearts, seven clubs and the ♠J. After B you still hold all four suits, two of them short, and only six hearts.

The 20 buried points count only if the attackers win the last trick. Holding 8 of the 12 trumps, both big jokers among them, the banker lost it in 2% of the deals after A, and the kitty added less than 1 point to the attackers' score on average. The difference came in the rest of the hand: the attackers reached 80 in 14% of the deals after A, against 57% after B.

> Not shown: the usual reason to empty a suit is to trump it later. The test didn't count trumping, so it can't say that's where the difference came from.

> How the deals were made: the other three hands were dealt at random from the cards you couldn't see. That ignores one thing you knew: an opponent had shown a ♥2 while declaring, and the deals didn't keep it in their hand.

## What happened

In the game our bot buried A. The attackers finished with 45 points, and the banker's side went up a level, from 2 to 3.

```cards
kind: levels
from: 2
to: 3
team: Banker's side
caption: 45 points is under 80, so the banker's side goes up one level.
```

For the general rules on what to bury, see [burying the kitty](/guides/burying-the-kitty). To try a bury of your own, [play a hand](/) against the bots.
