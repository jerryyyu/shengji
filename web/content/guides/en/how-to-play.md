---
title: "How to play Tractor (Sheng Ji): rules and one full hand"
description: The rules of Tractor (Sheng Ji, 拖拉机) for beginners, walked through one real hand from the deal and the trump call to the last trick and the score.
slug: how-to-play
order: 1
related: [cheat-sheet, pairs-tractors-throws, scoring-and-levels, declaring-trump, counting-cards]
updated: 2026-11-29
published: 2026-11-23
author: Jerry Yu
lang: en
schema: HowTo
toc: yes
---

This page walks through one real hand, dealt and played out by the game engine, and stops wherever beginners usually get lost. Tricks play out card by card; tap ▶ or step through them. The [cheat sheet](/guides/cheat-sheet) has the rules on one page.

Four players sit in two teams, partners opposite each other: North and South against East and West. Play goes round the table in that order: North, East, South, West.

## Deal and call trump

Two decks with all four jokers are shuffled together: 108 cards. Each player gets 25, one at a time, and the last 8 go face down in the middle. That pile is the kitty.

Both teams start at level 2, so 2s are the level rank this hand. While the cards come in, anyone who picks up a 2 can show it to make its suit trump. North got ♣2 as the 59th card dealt and showed it. Nobody had a pair of 2s or a pair of jokers to beat that, so clubs became trump.

This is the first hand of the game, so the player whose call stands becomes the banker: North. North and South defend. East and West attack. [Declaring trump](/guides/declaring-trump) covers who can beat a call.

## Learn which cards are trump

Trump is more than the trump suit. It's the jokers, then every card of the level rank, then the trump suit:

```cards
kind: ladder
trump: C
rank: 2
caption: Trump this hand: clubs, with 2 as the level rank. That is 36 of the 108 cards.
```

Two things trip up new players. The 2s of the other suits are trump, not spades, hearts or diamonds. And all trumps count as one suit: if someone leads a trump, a ♥2 follows it. Switch the suit and the level above to see how the order moves.

One case surprises even regular players. At level A, the trump suit's own A is a level card, so the K becomes the top plain trump:

```cards
cards: HA | SA CA DA | HK HQ HJ
check: order
trump: H
rank: A
labels: ♥A | Other As, equal | Then ♥K, ♥Q…
sep: >
caption: Hearts trump at level A: ♥A, then the As of the other three suits, then ♥K.
```

## The banker takes the kitty and buries 8

North picks up the 8 kitty cards, holding 33, and puts any 8 back face down. Those 8 are the new kitty.

```cards
cards: SA HK HJ D2 CK H9 D3 SK | S3 D3 H4 H6 DJ DQ D5 SK
labels: The kitty North picked up | What North buried
caption: North buried ♦5 and ♠K, 15 points. Remember that for the last trick.
```

Points in the kitty go to the attackers only if they win the last trick, and then they're multiplied. Burying points is a bet that your side takes that trick. [Burying the kitty](/guides/burying-the-kitty) covers the choice.

## Lead, follow, win the trick

The banker leads first. North led ♠A, everyone else had to play a spade, and the ♠A won. Whoever wins a trick leads the next.

The rule to learn first: **play the suit that was led if you have it.** If you don't, play anything. A trump can then win the trick.

On the third trick North led a pair, ♥J♥J. East held ♥A♥A and won with it. South had only ♥Q and ♥K left in hearts, no pair, so South had to play both, and the ♥K's 10 points went to the attackers:

```cards
kind: play
names: North | East | South | West
seats: N E S W
holds: HK HJ HJ H9 H9 H7 H7 | HA HA HQ H10 H10 H5 | HK HQ | H8 H8 H6 H5 H4 H3 H3
plays: HJ HJ | HA HA | HK HQ | H3 H3
trump: C
rank: 2
winner: 2
attack: 2 4
tally: 0 10
from: 121 2
say: North leads the pair ♥J♥J. | East has a higher heart pair, ♥A♥A, and plays it. | South holds hearts but no heart pair, so both hearts go: ♥Q and ♥K. | West owes a pair and gives the lowest, ♥3♥3. | East's ♥A♥A wins.
caption: Pair led: a pair of that suit if you have one, otherwise that suit's cards.
```

A pair or a tractor led must be answered with a pair or tractor of that suit if you have one. If you don't, you still play that suit's cards. [Pairs, tractors and throws](/guides/pairs-tractors-throws) has every case.

## Points are 5s, 10s and Kings

Only three ranks score. Each 5 is worth 5, each 10 and King 10. That's 200 points in the two decks.

The attackers keep the points in the tricks they win. The defenders' tricks count for nothing except keeping points away. East and West need 80 to win the hand.

## Ruff when you're out of a suit

On trick 4, East led ♠A and ♠K together: two singles in one lead. A lead that combines separate units like this is a throw (甩牌). One ♠A had gone on the first trick, so nobody could beat the ♠K, and the throw stood. North had no spades left and ruffed with two trumps:

```cards
kind: play
names: East | South | West | North
seats: E S W N
holds: SA SK SQ S10 S8 S8 S4 | SQ S7 S6 S5 S5 S4 | SJ SJ S9 S9 S7 | BJ C2 S2 D2 D2 CA CK CQ C8 C5 C4 C3 C3
plays: SA SK | S6 S4 | S9 S7 | C3 C3
out: 4
trump: C
rank: 2
winner: 4
attack: 1 3
tally: 10 10
from: 121 3
say: East throws ♠A and ♠K. Nobody can beat the ♠K, because the other ♠A is already gone. | South plays two spades. A throw of singles asks for no pairs. | West plays two spades. | North is out of spades and ruffs with ♣3♣3, the smallest trumps that match the shape. | Any two trumps beat a throw of two singles, so North wins.
caption: The ♠K's 10 points went to the defenders instead of the attackers.
```

On the next trick North led ♥K, by then the highest heart left. South, out of hearts, ruffed it with ♣K anyway. That's 20 points the attackers didn't get, but the ruff wasn't what saved them: North's ♥K was already winning.

## Throws, step by step

A throw is one lead, all in one suit, made of separate units: singles, pairs or tractors. A single, a pair or a tractor on its own is one unit and always stands, even when someone can beat it; they just win the trick. A throw stands only if **nobody else at the table, your partner included, could beat any unit of it with cards of the suit led.** A player who could only ruff doesn't count.

### When a throw fails

If anyone could beat a unit, the throw fails. You play only the unit that could be beaten (the lowest such unit, with singles counted below pairs and pairs below tractors) and take the rest back. Everyone sees what you tried.

```cards
kind: play
names: East | South | West | North
seats: E S W N
attempt: SA SQ SQ
holds: SA SQ SQ S5 | SK SK S7 | S9 S8 S3 | SJ S10 S4
plays: SQ SQ | SK SK | S8 S3 | SJ S4
trump: C
rank: 2
winner: 2
attack: 1 3
fail: South holds ♠K♠K, which beats the pair, so the throw fails. East plays only ♠Q♠Q and takes the ♠A back.
say: East tries ♠A together with ♠Q♠Q. | South tops the pair with ♠K♠K. | West has no spade pair: any two spades. | North has no pair either. | South wins with ♠K♠K. On this site the forced play is the whole penalty.
caption: A failed throw: the ♠A was safe, the pair wasn't. Many tables also charge 10 points per card; this site doesn't.
```

### Following a throw

You follow a throw with as many cards as were led, from the suit led if you have them. **For each pair in the throw you owe a pair, as far as your pairs go.** A tractor in the throw counts as its pairs.

```cards
kind: play
names: East | South | West | North
seats: E S W N
holds: SA SA SK S6 | SQ SQ S9 S4 | S10 S10 S7 S3 | SJ S8 S5
plays: SA SA SK | SQ SQ S4 | S10 S10 S3 | SJ S8 S5
trump: C
rank: 2
winner: 1
attack: 1 3
say: East throws ♠A♠A♠K: a pair and a single. Only an ace beats a King, and East holds both aces, so it stands. | South owes one pair: ♠Q♠Q, then any spade. ♠Q♠9♠4 would be illegal. | West's only pair is ♠10♠10, so the 10s go in, with ♠3. | North has exactly three spades and plays them all. | East's throw wins.
caption: One pair led, one pair owed. 35 points went to the attackers.
```

### A throw in trump

Trump can be thrown too. Everyone then follows with trumps, pairs included.

```cards
kind: play
names: North | East | South | West
seats: N E S W
holds: BJ BJ LJ CA C4 | H2 C9 C5 C5 | CK C10 C6 | C7 C3 D4
plays: BJ BJ LJ | C9 C5 C5 | CK C10 C6 | C7 C3 D4
trump: C
rank: 2
winner: 1
attack: 2 4
say: North throws both big jokers and a little joker. Nothing beats the pair, and only a big joker beats the little one. North holds both. | East owes one trump pair: ♣5♣5, plus ♣9. | South has no trump pair and plays three trumps, putting 20 points on a trick North is sure to win. | West has only two trumps, plays both, and adds ♦4. | North wins.
caption: The little joker was safe only because North held both big jokers.
```

The [last-trick throw](/guides/tough-last-trick-throw) shows what a throw on the final trick does to the kitty.

## The last trick and the kitty

Going into the last trick the attackers had 40, well short of 80. Each player had one card left, and North's was a small trump, ♣5:

```cards
kind: trick
names: North | East | South | West
plays: C5 | SQ | DJ | H2
trump: C
rank: 2
winner: 4
notes: | | | +30 from the kitty
caption: ♥2 is trump and beats ♣5. West wins the last trick for the attackers.
```

West's ♥2 was a level card, so trump, and it outranks every plain club. The attackers took the last trick, which earns them the kitty: 15 points, doubled because the last lead was a single card. A pair would have made it four times. The 5 in the trick plus 30 from the kitty took the attackers from 40 to 75.

## Count the score and move the levels

At 75 the attackers fell 5 short, so the defenders win and go up one level:

```cards
kind: levels
from: 2
to: 3
team: North–South
caption: 40 to 75 points: the defenders go up 1 level. Under 40 they'd go up 2; 0 points, 3.
```

The defenders won, so the banker's partner, South, is banker for the next hand. It's played at North–South's level, 3. Had the attackers reached 80, the deal would have passed to them, and from 120 they'd have gone up too. [Scoring and levels](/guides/scoring-and-levels) has the full table, and the [score calculator](/guides/score-calculator) works out any hand.

A team wins the game by reaching Ace and then winning a hand at Ace as the defenders.

## Your turn

Four positions. Clubs are trump and 2s are the level rank. Pick a play, then open the answer.

```cards
kind: quiz
trump: C
rank: 2
ask: West leads ♠Q♠Q. Which two cards do you play?
names: West
plays: SQ SQ
hand: SK SJ S3 S3 H4 D9
options: SJ SK | S3 S3 | S3 SK
legal: no | yes | no
answer: 2
why: You hold a spade pair, so you owe it, even though ♠3♠3 loses. Two odd spades are legal only when you have no spade pair.
```

```cards
kind: quiz
trump: C
rank: 2
ask: East leads ♦J, your partner South takes it with ♦A, and West plays ♦4. You're last and out of diamonds. What do you play?
names: East | South | West
plays: DJ | DA | D4
hand: C8 C3 HK H6 S10 S4
options: C3 | HK | S4
legal: yes | yes | yes
wins: 4 | 2 | 2
answer: 2
why: Your partner's ♦A already wins and nobody plays after you, so give the trick your ♥K: 10 points your side keeps. Ruffing wins nothing more and spends a trump.
```

```cards
kind: quiz
trump: C
rank: 2
ask: One ♠A has already been played. You lead, holding ♠A ♠K♠K ♠7. Which throw is sure to stand?
hand: SA SK SK S7
gone: SA
options: SA SK SK | SK SK S7 | SA S7
stands: yes | no | no
answer: 1
why: Nothing beats your ♠A, and only ♠A♠A beats ♠K♠K, which can't exist with one ace gone, so ♠A♠K♠K stands whatever the others hold. The other two can fail: if another player holds a single spade higher than ♠7 (♠8 to ♠Q), the throw fails and you play the ♠7 alone.
```

```cards
kind: quiz
trump: C
rank: 2
ask: East throws ♠A♠A♠K and it stands. What do you play?
names: East
plays: SA SA SK
hand: SQ SQ S9 S4 C5 C3 C3 H7
options: SQ S9 S4 | SQ SQ S4 | C3 C3 C5
legal: no | yes | no
answer: 2
why: The throw holds one pair, so you owe one spade pair, ♠Q♠Q, plus one more spade. You can't ruff while you still hold spades.
```

## What this hand teaches

- North's 15 buried points nearly cost the hand. Without the last-trick bonus the attackers had 45.
- With points in the kitty, the banker wants a winner left for the last trick. North led the big joker one trick early and was left with ♣5.
- North's ruff on trick 4 kept 10 points from the attackers. Once you're out of a suit, your trumps take the 10s and Kings the others have to play.

Next: the [cheat sheet](/guides/cheat-sheet) for the rules on one page, [pairs, tractors and throws](/guides/pairs-tractors-throws) for every follow rule, and the [toughest decisions](/guides/toughest-decisions) to test yourself on real hands.
