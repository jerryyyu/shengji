---
title: "How to win at Sheng Ji (Tractor): 6 habits of strong players"
description: "Six habits that win Sheng Ji (Tractor) hands: count points and trumps, plan your first leads, bury safely, feed won tricks, keep big trumps for the end."
slug: how-to-win
order: 9
related: [bad-hand, counting-cards, burying-the-kitty, pairs-tractors-throws, toughest-decisions]
updated: 2026-12-03
published: 2026-12-03
author: Jerry Yu
lang: en
toc: yes
---

Once you know the rules, most hands are won or lost on six things: two counts you keep in your head, a plan for your first few leads, the bury, when you give your partner points, and what you save for the last trick. The worked hand below is a real deal from this site's engine, and every lead in it was checked with the app's Advanced bot.

## 1. Count the points

There are 200 points in the two decks: eight 5s (40), eight 10s (80) and eight Kings (80). The attackers need 80. Keep two running numbers: what the attackers have taken, and what is still out.

Points still out = 200 − points already played − points in your hand − (if you're the banker) points you buried

Here's a real hand. Hearts are trump at level 2, you're the banker, and you've won the first four tricks, 60 points in all. The attackers have 0. You still hold ♣K♣K♣10♣5, 35 points, and you buried ♠5. The other three players have played 40 points onto your tricks.

200 − 60 − 35 − 5 = 100

So 100 points are left in the other three hands, some of them in your partner's. The attackers need 80 of those 100. [Counting cards](/guides/counting-cards) shows how to keep this count, and the trump count below, without writing anything down.

## 2. Count the trumps

With a trump suit there are 36 trumps: 4 jokers, the eight cards of the level rank and the other 24 cards of the trump suit. In no trump there are only 12, the jokers and the level cards.

Start from 36, take away the ones in your hand and the ones you buried, then take one away for every trump someone else plays. In the hand above you held 11 trumps after the bury, so 25 were out. In tricks 2, 3 and 4 the other players played 3, 3 and 6 trumps:

25 − 12 = 13

Thirteen trumps left among three players, after four tricks. Count the top ones on their own too: you hold both ♥2s and one of each joker, so only one big joker and one little joker can still beat your level cards.

## 3. Plan your first four leads

This is the whole hand at the start of play. The bury, chosen by the Advanced bot, emptied diamonds and put one point card in the kitty, the ♠5.

```cards
cards: BJ LJ H2 H2 S2 C2 D2 HJ H9 H6 H3 | CA CK CK CQ CQ C10 C7 C7 C6 C5 | SJ SJ S10 S10
labels: Trumps (11) | Clubs (10) | Spades (4)
caption: The banker's 25 cards after the bury: no diamonds, four spades that form a tractor, and a long club suit.
```

The plan, lead by lead:

1. **Get rid of the short suit in one play.** ♠J♠J♠10♠10 is a tractor (at level 2, J and 10 are next to each other). In spades only a higher tractor beats it, and with one ♠Q in your kitty the only one possible is ♠K♠K♠A♠A. A player out of spades could still trump it, but only with a tractor of trumps. After this, you're out of spades and can trump them.
2. **Pull trumps with a single level card.** Lead ♦2. Off-suit 2s are equal to each other, and the ♥2s are both yours, so only a joker beats it.
3. **Again with ♠2,** for the same reason.
4. **Then the ♥2 pair.** Only a pair of jokers could beat it, and you hold one of each, so nobody has one. A player who has a pair of trumps must play it under yours.

Keep the clubs. Ten clubs are worth more once the trumps are drawn and nobody can trump them.

```cards
kind: trick
names: You | Left | Partner | Right
plays: SJ SJ S10 S10 | SA SA S4 S4 | SK S7 S6 S3 | S9 S9 S6 S3
trump: H
rank: 2
winner: 1
notes: leads the tractor | two pairs, no tractor | |
caption: Trick 1 as played. Two pairs of spades don't beat a tractor, and your side takes 30 points.
```

```cards
kind: trick
names: You | Left | Partner | Right
plays: H2 H2 | H8 H9 | HK HK | H5 H5
trump: H
rank: 2
winner: 1
notes: | no trump pair | gives you 20 |
caption: Trick 4. Your partner sees the ♥2 pair can't lose and plays the ♥K pair under it: another 30 points.
```

We asked the Advanced bot for its lead 20 times before each trick. It led the spade tractor, the ♠2 and the ♥2 pair 20 times out of 20. Before trick 2 it led a trump 18 times out of 20 (♦2 13 times, ♥J 4 times, ♣2 once). The site's rule-based bot wanted to throw ♣A♣K♣K♣Q♣Q every time instead. The bot's margins here were small, about a tenth to a quarter of a level on this one deal, so take the plan as an example of the thinking, not a rule for every hand.

The habit is the order: empty a short suit, then draw trumps with cards only the top trumps beat, and hold your long suit until it's safe.

## 4. Bury points only when you can hold the last trick

The kitty's points count only if the attackers win the last trick, and then they're multiplied by twice the number of cards led to it: ×2 for a single, ×4 for a pair, ×8 for a tractor of two pairs. [Scoring and levels](/guides/scoring-and-levels) has the arithmetic.

```cards
cards: D4 D8 DJ | C3 C4 | S5 S8 SQ
labels: Every diamond | Two low clubs | ♠5 is the only point card
caption: The Advanced bot's bury in the hand above. It made a void in diamonds and buried 5 points.
```

That ♠5 is a calculated risk. If the attackers win the last trick with a pair, it's worth 5 × 4 = 20 to them. The banker held 11 trumps, both ♥2s and a big and a little joker, so it expected to win the last trick. With fewer trumps, bury no points at all. [Burying the kitty](/guides/burying-the-kitty) has the full method, and [toughest decision 1](/guides/tough-bury-short-suits) is a strong banker's bury where burying points to make a void tested better.

## 5. Give your partner points only when the trick is won

When your partner's card is already winning and nobody after you can beat it, play your 10s and Kings on it. For example:

```cards
kind: trick
names: Left | Partner | Right | You
plays: SQ | SA | S7 | S10
trump: H
rank: 2
winner: 2
notes: | highest | | play last, add 10
caption: Hearts are trump. You play last and your partner's ♠A has won, so your ♠10 adds 10 points to your side.
```

The danger is feeding a trick that isn't safe yet. If someone plays after you, count the cards that could still beat your partner's. In [toughest decision 3](/guides/tough-dont-feed-the-trick) only one higher spade was left, but the last player held it in 241 of 256 test deals, and feeding a 10 lost the trick almost every time. When your partner's play can't be beaten, as with the throw in [toughest decision 2](/guides/tough-feed-partners-throw), pile on everything: feeding came out 0.9 levels a hand better there.

## 6. Keep your biggest trumps for the end

The last trick decides the kitty. A banker who spends the big jokers early can lose the last trick and the kitty with it.

In [toughest decision 4](/guides/tough-keep-the-big-jokers) the banker could win a 10-point trick for sure with a pair of big jokers. Over 256 test deals, spending them gave the attackers the last trick 65% of the time, and keeping them 15 to 17%. Keeping them came out about two-thirds of a level a hand better.

The same count works for the attackers. If you can lead a trump pair to the last trick, buried points count ×4 instead of ×2, so a pair you'd otherwise spend in the middle of the hand can be worth more held back.

## With a bad hand

Some hands have few trumps, no pairs and points spread out. Then your job is to help your partner win: feed points when your partner has the trick, play small when the other side has it, and lead the suit your partner is out of. [How to play a bad hand](/guides/bad-hand) takes one such hand through five positions.

To see these habits under pressure, try [the toughest decisions](/guides/toughest-decisions). For how pairs, tractors and throws beat one another, see [pairs, tractors and throws](/guides/pairs-tractors-throws).
