---
title: Sheng Ji rules (升级 / Tractor / 80 Points)
seotitle: "Sheng Ji Rules (Tractor, 80 Points): Full Reference"
description: Every Sheng Ji (升级, Tractor) rule on one page: dealing, declaring, trump order, pairs and tractors, throws, the kitty and scoring. Variants noted.
updated: 2026-12-22
published: 2026-11-12
lang: en
---

Also called Tractor (拖拉机), 80 Points (八十分) and 双升. These are the rules as played on this site. New here? [Learn with one real hand](/guides/how-to-play).

## Card order {#card-order}

Big jokers, little jokers, the trump suit's level card, the other three level cards (equal), then the rest of the trump suit from the top.

```cards
cards: BJ | LJ | H2 | S2 C2 D2 | HA HK HQ HJ H10 H9 H8 H7 H6 H5 H4 H3
check: order
trump: H
rank: 2
labels: Big joker | Little joker | ♥2 | Other 2s, equal | The rest of the hearts
sep: >
caption: Hearts trump, 2 as the level rank. 36 trumps in all: 4 jokers, 8 level cards and the other 24 hearts.
```

- All trumps count as one suit when following.
- Each side suit runs A, K, Q, J, 10 down to 2, with the level rank taken out.
- When two equal cards are played to a trick, the one played first wins.
- With no trump suit, only the jokers and the 8 level cards are trump. The level cards are then all equal.

## Points {#points}

| Card | Points | In two decks |
| --- | --- | --- |
| 5 | 5 | 8 cards, 40 points |
| 10 | 10 | 8 cards, 80 points |
| K | 10 | 8 cards, 80 points |

200 points in all. Only the attackers collect: the points in every trick they win, whoever played them. They need **80** to win the hand.

## Scoring {#scoring}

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

If the attackers win the last trick, they also score the points in the kitty, multiplied by twice the number of cards led to that trick:

| Last trick led with | Kitty points × |
| --- | --- |
| A single | ×2 |
| A pair | ×4 |
| A pair and a single | ×6 |
| A tractor of two pairs | ×8 |

If the defenders win the last trick, the kitty scores nothing.

**Next banker:** if the defenders win, the banker's partner. If the attackers win, the player after the banker.

[Scoring and levels](/guides/scoring-and-levels) works through real hands, and the [score calculator](/guides/score-calculator) does any hand.

## What beats what {#beats}

| Lead | It is beaten by |
| --- | --- |
| Single | A higher card of the suit, or any trump once you're out |
| Pair | A higher pair of the suit, or a trump pair once you're out |
| Tractor | A higher tractor of the same length, or a trump tractor of that length once you're out |
| Throw | Only a trump play of the same shape, once you're out |

Playing trump on a suit you're out of is a ruff. A higher trump play of the same shape beats an earlier ruff.

```cards
kind: trick
names: You | West | Partner | East
plays: SA | SA | S4 | H3
trump: H
rank: 2
winner: 4
notes: leads | ties, doesn't win | | out of ♠, ruffs
caption: Hearts trump. West's ♠A only ties yours, so yours stays on top. East has no spades and ruffs with ♥3, the lowest trump.
```

## Players and levels {#players}

Four players in two fixed teams, partners opposite. The banker and partner are the defenders, and the other two are the attackers. Two decks with all four jokers make 108 cards: 25 each, and the last 8 are the kitty. Play goes clockwise, so the player on your left plays after you.

Each team has a level. Both start at 2, unless the room's host picks a later start, and go up through 10, J, Q and K to A. A hand is played at the banker's team's level, and the 8 cards of that rank are the level cards.

A team stops at A. To win the game, it has to win a hand at A as the defenders.

## Declaring trump {#declaring}

- **Showing a card:** while the cards are dealt, anyone may show a level card to make its suit trump.
- **Overcalling:** each new show must be stronger: one level card < a pair of level cards < two little jokers < two big jokers. A single can't replace a single, and a pair of level cards can't replace another. A single joker can't be shown.
- **No trump:** a pair of jokers means there is no trump suit.
- **The window:** it closes 5 seconds after the last card, or sooner once everyone passes, with at least 3 more seconds after each new show.
- **Nobody declares:** the first non-joker card in the kitty sets the trump suit.
- **The first hand:** the player whose declaration stands becomes the banker. If nobody declared, the banker is the player dealt the first card. After that the last result decides the banker, and declaring only picks trump.

When to show, and when to overcall your partner, is in [declaring trump](/guides/declaring-trump).

## The kitty {#kitty}

The banker picks up the 8 kitty cards and puts any 8 back face down, trumps and points included. The banker leads the first trick. [Burying the kitty](/guides/burying-the-kitty) covers what to put down.

## Pairs, tractors and throws {#plays}

- **Single:** any one card.
- **Pair:** two identical cards, same suit and rank. ♠9♥9 is not a pair, and neither are two level cards of different suits.
- **Tractor:** two or more pairs of one suit, next to each other in rank. The level rank leaves its suit and closes the gap: with 8 as the level rank, ♠7♠7♠9♠9 is a tractor.
- **Throw (甩牌):** several of these led together, all in one suit, like ♠A♠A♠K.

```cards
cards: S9 S9 | S7 S7 S8 S8 | HA HA S2 S2 | S2 D2
check: combos
trump: H
rank: 2
labels: Pair | Tractor | Trump tractor | Not a pair
marks: good | good | good | bad
caption: Hearts trump, 2 as the level rank. ♥A sits right below the off-suit 2s, so ♥A♥A♠2♠2 is a tractor.
```

At the top of trump each of these is one step: the highest plain trump-suit card, the other level cards, the trump-suit level card, the little jokers, the big jokers. When Aces are the level, that plain card is the K:

```cards
cards: HK HK SA SA | SA SA HA HA | HQ HQ HK HK SA SA
check: combos
trump: H
rank: A
labels: Tractor | Tractor | Tractor of three pairs
marks: good | good | good
caption: Hearts trump, Aces as the level: ♥K, then ♠A ♣A ♦A (equal), then ♥A.
```

A throw stands only if no other player, your partner included, could beat any part of it with cards of the suit led. If someone could, it fails: you play only the lowest part that could be beaten and take the rest back. Singles are lower than pairs, and pairs lower than tractors.

```cards
kind: throw
cards: SA SQ SQ
forced: SQ SQ
trump: H
rank: 2
others: SK SK
caption: Someone holds ♠K♠K, so the ♠Q♠Q could be beaten. It is played alone, and the ♠A goes back to the hand.
```

A failed throw costs no points here. A player who could ruff the throw doesn't make it fail. More examples are in [pairs, tractors and throws](/guides/pairs-tractors-throws).

## Following {#following}

Play as many cards as were led. The winner of a trick leads the next.

| You hold of the led suit | You must play |
| --- | --- |
| As many cards as were led, or more | Only that suit. If pairs were led, at least as many pairs as were led, or every pair you have if you hold fewer. More pairs are fine. If a tractor was led and you hold one of the same length, a tractor. |
| Fewer cards than were led | All of them, then anything |
| None | Anything |

## House rules {#regional}

Where tables often differ, and what this site does:

- **Permanent trump 2s (常主):** some tables make every 2 a trump. Here only the jokers, the level cards and the trump suit are.
- **Failed throws:** many tables add a penalty of 10 points per card. There is none here.
- **The kitty multiplier:** some tables count twice the longest part of the last lead, or a flat ×2. Here every card led counts.
- **Burying again after an overcall (炒底):** here the banker takes the kitty once, after declaring closes.
- **Nobody declares:** some tables play without trump, or redeal. Here the kitty sets it.
- **Finding Friends (找朋友):** a variant for bigger tables, usually five to seven players with three or more decks. The banker names a card, and whoever plays it joins the banker for that hand. This site plays only the four-player game.

The other names and the full comparison are in [one game, four names](/guides/names-and-variants).

## FAQ {#faq}

### How many players does Sheng Ji need?

Four, in two fixed partnerships: you and the player sitting across from you.

### Is Sheng Ji the same as Tractor and 80 Points?

Yes. Sheng Ji (升级, level up), Tractor (拖拉机) and 80 Points (八十分) are names for the same four-player, two-deck game. Finding Friends (找朋友) is a variant for more players and decks.

### What is a tractor in Sheng Ji?

Two or more pairs of one suit next to each other in rank, such as ♠7♠7♠8♠8, led as one play. The others must follow with a tractor of the same length in that suit if they have one, and otherwise with as many pairs as they can.

### Can I play against bots?

Yes. The site's own computer players fill any empty seat, so you can play a full game alone or with one to three friends.

### Can I play offline?

In the iPhone and iPad app, yes: with no connection it plays a game against the bots on your device.

### Do I need an account?

No. You can play as a guest by typing a name. Signing in is optional; it keeps your games and gives you a rating for ranked play.

### Is it free?

Yes, and there are no ads. Some companion looks can be bought in the iPhone and iPad app.
