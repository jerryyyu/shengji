---
title: "Sheng Ji (Tractor) cheat sheet: card order, points and scoring"
description: The rules of Sheng Ji (升级, Tractor) on one page: which cards are trump and in what order, the plays, how to follow, the points, the level table, declaring and burying, and ten tips for beginners.
slug: cheat-sheet
order: 2
related: [how-to-play, pairs-tractors-throws, scoring-and-levels, counting-cards, toughest-decisions]
updated: 2026-11-29
published: 2026-11-29
author: Jerry Yu
lang: en
schema: FAQPage
---

Four players, two teams, partners opposite. Two decks with all four jokers: 108 cards, 25 each, 8 in the kitty. Each hand is played at the banker's team's level, and the cards of that rank, the level cards, are trump. Every section links to the guide that explains it. The [rules page](/rules) has the full text.

## Card order

All trumps count as one suit when following. Highest first, with hearts trump and 2 as the level rank:

```cards
cards: BJ | LJ | H2 | S2 C2 D2 | HA HK HQ HJ H10 H9 H8 H7 H6 H5 H4 H3
check: order
trump: H
rank: 2
labels: Big joker | Little joker | ♥2 | Other 2s, equal | The rest of the hearts
sep: >
caption: 36 trumps in all: 4 jokers, 8 level cards and the other 24 hearts.
```

Each side suit runs A, K, Q, J, 10 down to 2, with the level rank taken out. When two equal cards are played to a trick, the one played first wins.

A pair of jokers shown while declaring means no trump suit. Then only the jokers and the level cards are trump, 12 in the deck:

```cards
cards: BJ | LJ | S2 H2 C2 D2
check: order
trump: NT
rank: 2
labels: Big joker | Little joker | All 2s, equal
sep: >
caption: No trump. Every suit, hearts included, is a side suit.
```

More in [how to play](/guides/how-to-play) and [declaring trump](/guides/declaring-trump).

## Points

| Card | Points | In two decks |
| --- | --- | --- |
| 5 | 5 | 8 cards, 40 points |
| 10 | 10 | 8 cards, 80 points |
| K | 10 | 8 cards, 80 points |

200 points in all. Only the attackers collect: the points in every trick they win, whoever played them. The attackers need **80**. Points buried in the kitty count only if the attackers win the last trick (see scoring below).

## Plays

- **Single:** any one card.
- **Pair:** two identical cards, same suit and rank. ♠9♥9 is not a pair, and neither are two level cards of different suits.
- **Tractor:** two or more pairs of one suit, next to each other in rank. The level rank leaves its suit and closes the gap: with 8 as the level rank, ♠7♠7♠9♠9 is a tractor. In trump, the highest trump-suit card that isn't a level card, the other level cards, the trump-suit level card, the little jokers and the big jokers are each one step. That card is the trump-suit A, or the K when Aces are the level.
- **Throw (甩牌):** several units of one suit led together, like ♠A♠A♠K. It stands only if nobody at the table, your partner included, could beat any unit of it with that suit.

```cards
cards: S9 S9 | S7 S7 S8 S8 | HA HA S2 S2 | S2 D2
check: combos
trump: H
rank: 2
labels: Pair | Tractor | Trump tractor | Not a pair
marks: good | good | good | bad
caption: Hearts trump, 2 as the level rank. ♥A sits right below the off-suit 2s, so ♥A♥A♠2♠2 is a tractor.
```

When Aces are the level, the ♥A is a level card, so ♥K is the card just below the off-suit Aces:

```cards
cards: HK HK SA SA | SA SA HA HA | HQ HQ HK HK SA SA
check: combos
trump: H
rank: A
labels: Tractor | Tractor | Tractor of three pairs
marks: good | good | good
caption: Hearts trump, Aces as the level: ♥K, then ♠A ♣A ♦A (equal), then ♥A.
```

If a throw fails, you play only its lowest unit that could be beaten and take the rest back. Singles are lower than pairs, pairs lower than tractors:

```cards
kind: throw
cards: SA SQ SQ
forced: SQ SQ
trump: H
rank: 2
others: SK SK
caption: Someone holds ♠K♠K, so the ♠Q♠Q could be beaten. It is played alone, and the ♠A goes back to the hand.
```

On playshengji.com a failed throw costs nothing else. Many tables add 10 points per card; see [names and variants](/guides/names-and-variants). The details are in [pairs, tractors and throws](/guides/pairs-tractors-throws).

## Following

Play as many cards as were led. Then:

| You hold of the led suit | You must play |
| --- | --- |
| As many cards as were led, or more | Only that suit. If pairs were led, at least as many pairs as were led, or every pair you have if you hold fewer. More pairs are fine. If a tractor was led and you hold one of the same length, a tractor. |
| Fewer cards than were led | All of them, then anything |
| None | Anything |

| Lead | It is beaten by |
| --- | --- |
| Single | A higher card of the suit, or any trump once you're out |
| Pair | A higher pair of the suit, or a trump pair |
| Tractor | A higher tractor of the same length, or a trump tractor of that length |
| Throw | Only a trump play of the same shape |

A higher trump play of the same shape beats an earlier ruff.

```cards
kind: trick
names: You | West | Partner | East
plays: SA | SA | S4 | H3
trump: H
rank: 2
winner: 4
notes: leads | ties, doesn't win | | out of ♠, ruffs
caption: West's ♠A only ties yours, so yours stays on top. East has no spades and ruffs with ♥3, the lowest trump.
```

## Scoring

| Attackers' points | Result |
| --- | --- |
| 0 | Defenders up 3 |
| 5 to 35 | Defenders up 2 |
| 40 to 75 | Defenders up 1 |
| 80 to 115 | Attackers take the deal, no level change |
| 120 to 155 | Attackers take the deal and go up 1 |
| 160 to 195 | Attackers up 2 |
| 200 to 235 | Attackers up 3 |
| 240 to 275 | Attackers up 4, and so on |

If the attackers win the last trick, the kitty's points are added, multiplied by twice the number of cards led to that trick:

| Last trick led with | Kitty points × |
| --- | --- |
| A single | ×2 |
| A pair | ×4 |
| A pair and a single | ×6 |
| A tractor of two pairs | ×8 |

If the defenders win the last trick, the kitty scores nothing. Some tables count the multiplier from the longest part of the lead instead; this site counts every card.

Next banker: if the defenders win, the banker's partner; if the attackers win, the player after the banker. Levels run 2 up to A, and a team stops at A. To win the game, win a hand at A as the defenders. Full worked numbers are in [scoring and levels](/guides/scoring-and-levels), and the [score calculator](/guides/score-calculator) does any hand.

## Declaring and burying

- **Declaring:** while the cards are dealt, show a level card to make its suit trump. Each show must be stronger: one level card < a pair of level cards < two little jokers < two big jokers. A single can't replace a single, and a pair can't replace a pair. A single joker can't be shown.
- **The window** on playshengji.com: until 5 seconds after the last card, or sooner once everyone passes, with at least 3 more seconds after each new show. If nobody shows, the first non-joker card in the kitty sets the trump suit.
- **The first hand:** the player whose show stands becomes banker; if nobody showed, the player dealt the first card. After that the last result decides the banker, and declaring only picks trump.
- **Burying:** the banker picks up the 8 kitty cards and puts any 8 back face down. Anything may be buried, trumps and points included. The banker leads the first trick.

See [declaring trump](/guides/declaring-trump) and [burying the kitty](/guides/burying-the-kitty).

## Ten tips for your first games

1. **Count before you call.** A suit hand has 36 trumps, about 8 in a 25-card hand. Jokers, the trump-suit level card and trump pairs win tricks; length alone doesn't. ([Declaring trump](/guides/declaring-trump))
2. **Don't overcall your partner** unless your suit is clearly better. A show usually means length in that suit.
3. **Bury a short suit.** Empty a side suit of one to three cards, so you can ruff it. Keep trumps, pairs, and aces in the suits you keep. ([Burying the kitty](/guides/burying-the-kitty))
4. **Don't bury points with fewer than about 10 trumps.** You probably won't win the last trick, and a pair led to it makes them worth four times as much.
5. **Don't break pairs without a reason.** When a pair is led to you, you need a pair to stop a cheap win, and your own pairs force the others to answer in pairs.
6. **Ruff once you're out of a suit.** Your trumps take the 10s and Kings the others have to play. ([How to play](/guides/how-to-play))
7. **Count trumps out:** 36, or 12 with no trump, minus yours, minus any you buried, minus each one played. Once both big jokers have gone, a little joker is the top card. ([Counting cards](/guides/counting-cards))
8. **Count the led suit before you feed points.** If a higher card is still out and the player after you can use it, trump instead. ([Toughest decisions 3](/guides/tough-dont-feed-the-trick))
9. **Pile points on your partner's trick when nobody after you can take it**, such as a throw that stood and can only be ruffed in the same shape. ([Toughest decisions 2](/guides/tough-feed-partners-throw))
10. **Save your big trumps for the last trick when the kitty matters**, and lead it with as many cards as will stand: three unbeatable pairs make the kitty ×12. ([Toughest decisions 4](/guides/tough-keep-the-big-jokers) and [5](/guides/tough-last-trick-throw))

## FAQ

### What beats what in Sheng Ji?

Trump beats every side suit. Inside trump the order is big jokers, little jokers, the level card of the trump suit, the other level cards (equal), then the rest of the trump suit from the top down: A, or K when Aces are the level. In a side suit A is high. A pair, tractor or throw is beaten only by the same shape: higher in the led suit, or in trump once a player is out of that suit.

### How many points do you need to win in Tractor?

The attackers need 80 of the 200 points to take the deal, and 120 to go up a level as well. Below 80 the defenders go up: one level from 40 to 75, two from 5 to 35, three at 0. Each 40 points above 120 is one more level for the attackers.

### What is a tractor in Sheng Ji?

Two or more pairs of the same suit next to each other in rank, such as ♠7♠7♠8♠8. It is led as one play, and the others must follow with a tractor of the same length in that suit if they have one. Only a higher tractor of the same length, or a trump tractor of that length, beats it.

### What happens when a throw fails?

If any other player could beat one unit of the throw with cards of the suit led, the throw fails. You play only the lowest unit that could be beaten and take the rest back. On playshengji.com there is no point penalty; many other tables charge 10 points per card.
