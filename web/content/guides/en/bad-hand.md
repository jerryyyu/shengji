---
title: "How to play a bad hand in Sheng Ji (Tractor): 5 rules"
description: "Few trumps, no pairs, points spread thin? Five rules for a bad Sheng Ji (Tractor) hand, each a real position checked with the app's Advanced bot."
slug: bad-hand
order: 10
related: [how-to-win, toughest-decisions, burying-the-kitty, counting-cards]
updated: 2026-12-03
published: 2026-12-03
author: Jerry Yu
lang: en
---

With a bad hand your job isn't to win tricks. It's to help your partner win them. Here is one bad hand and five positions from it. We put every position to the app's Advanced bot three times, and the play below is the one it chose each time.

## The hand

Level 2, hearts are trump. You're an attacker, and the banker plays right after you.

```cards
cards: H3 H6 H8 HJ C2 D2 | S3 S4 S5 S6 S8 S9 SJ SQ SK | D3 D4 D5 D7 D8 D9 D10 DQ | C4 C9
labels: Trumps (6) | Spades (9) | Diamonds (8) | Clubs (2)
caption: ♣2 and ♦2 are level cards, so they're trumps. No jokers, no ♥2, no aces and no pairs.
```

Six trumps, where an average hand has just over 8 (36 trumps × 25 cards ÷ 108). No pairs, which happens in about 3 hands in 100 ([Sheng Ji by the numbers](/guides/sheng-ji-by-the-numbers)). And 30 points spread over four cards: ♠5, ♠K, ♦5 and ♦10.

We built this hand to be bad, and set up each position from it. The bot's preferences below are its own estimates from one search per try, not the 256-deal tests of [the toughest decisions](/guides/toughest-decisions).

## 1. Your partner has the trick won: feed points

You've already played both your clubs. The banker leads ♣K, your partner takes it over with ♣A, and the banker's partner plays ♣3. You play last.

```cards
kind: trick
names: Banker | Partner | Banker's partner | You
plays: CK | CA | C3 | D10
trump: H
rank: 2
winner: 2
notes: leads | highest | | out of clubs
caption: Nobody plays after you, so the ♣A has won. Your ♦10 adds 10 points to your side's 10 from the ♣K.
```

- **♦10:** the bot's play every time.
- **Trump with ♥3, ♥J or ♣2:** you win a trick your partner had already won and spend a trump you'll want later. The bot rated these a little lower.
- **♠3:** gives nothing. The bot rated it lowest.

## 2. The other side has it: play small

The banker leads ♦A. Your partner plays ♦6 and the banker's partner ♦J. You play last, and the trick is the banker's whatever you do.

```cards
kind: trick
names: Banker | Partner | Banker's partner | You
plays: DA | D6 | DJ | D3
trump: H
rank: 2
winner: 1
notes: leads | | | 0 points
caption: The ♦A wins. Your ♦3 gives the banker nothing.
```

The bot always followed with a diamond worth nothing, the ♦3 twice and the ♦7 once. It rated ♦5 second-lowest and ♦10 lowest of all your diamonds. Points you follow with here go to the banker's side for good.

## 3. Lead the suit your partner is out of

On trick 1 the banker led ♦A and your partner trumped it with ♥5: your partner has no diamonds. Later you win a trick with ♠K, and it's your lead.

```cards
kind: trick
names: Banker | Partner | Banker's partner | You
plays: DA | H5 | D6 | D3
trump: H
rank: 2
winner: 2
notes: leads | no diamonds | |
caption: Trick 1. Your partner trumps the ♦A, and you've learned where the diamonds aren't.
```

Lead ♦10, the bot's choice every time. Your partner can trump it, and the 10 points go with it. ♠Q looks like a natural lead from nine spades, but the ♠As are still out, and the bot rated ♠Q 0.07 to 0.10 of a level lower.

You can't always see your partner's void this clearly. In a version of this position where your partner followed the ♦A with a diamond, the bot still led ♦10 or ♦Q.

## 4. Empty a short suit, then trump even a trick with no points

With two clubs, play them early. After that, when the banker's partner leads ♣A, there are no points in the trick, but trump it anyway.

```cards
kind: trick
names: Banker's partner | You
plays: CA | C2
trump: H
rank: 2
winner: 2
winlabel: winning so far
caption: You're out of clubs. ♣2 is a level card, so it's a trump and beats the ♣A.
```

This one corrected us. Our first draft said the opposite: with only six trumps, don't spend one on a trick that holds no points. The bot disagreed by a wide margin. It trumped every time, and rated every trump about half a level above every discard. Winning the trick gives you the lead, and the lead is how you get to play a suit your partner is out of.

Trumping your partner's trick is still a waste, as in rule 1. The difference is who would win the trick without you.

## 5. As a weak banker, bury no points

Now give yourself the same 25 cards as the banker. The kitty holds ♥Q ♥5 ♠A ♠10 ♦K ♣7 ♣10 ♣J, and you have 33 cards to bury 8 from.

```cards
cards: C4 C7 C9 D3 D4 D7 S3 S4 | C4 C7 C9 C10 CJ D3 D4 S3
labels: The bot's bury: 0 points | Empty clubs, ♣10 included
marks: good | bad
caption: The bot buried the same eight low cards three times out of three.
```

Emptying clubs looks tidy, but it puts the ♣10 in the kitty. With few trumps you may not win the last trick, and if the attackers do, buried points count ×2 for a single led and ×4 for a pair: the ♣10 alone costs at least 20. We didn't test that bury; it just isn't what the bot chose.

A banker with plenty of trumps can bury points to make a void. [Toughest decision 1](/guides/tough-bury-short-suits) is one, with both big jokers. The difference is whether you expect to win the last trick.

## The five rules

1. Your partner has the trick won: feed points.
2. The other side has it: play small.
3. Lead the suit your partner is out of.
4. Empty a short suit, then trump even a trick with no points.
5. As a weak banker, bury no points.

For the habits that win the good hands, see [how to win at Sheng Ji](/guides/how-to-win). For five harder positions, each tested over 256 deals, see [the toughest decisions](/guides/toughest-decisions).
