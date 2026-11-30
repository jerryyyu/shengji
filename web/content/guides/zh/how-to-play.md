---
title: 升级（拖拉机）怎么打：完整打一局给你看
description: 用一局真实的牌，从发牌、亮主、埋底，一直讲到最后一轮抠底和算分升级。
slug: how-to-play
order: 1
related: [cheat-sheet, pairs-tractors-throws, scoring-and-levels, declaring-trump, counting-cards]
updated: 2026-11-29
published: 2026-11-23
author: Jerry Yu
lang: zh
schema: HowTo
toc: yes
---

下面这局不是编的：电脑随机发牌，机器人从头打到尾。新手最容易卡住的地方，都会停下来讲。出牌可以一张一张看：点 ▶ 自动播放，也可以一步一步点。只想查规则，看[速查表](/zh/guides/cheat-sheet)。

四个人分两队，对家是队友：南北一队，东西一队。出牌顺序是北、东、南、西，轮着来。

## 发牌、亮主

两副牌加四张王，一共 108 张。每人一张一张摸，摸到 25 张，最后 8 张扣在桌子中间，这就是底牌。

两队都从 2 打起，所以这局的级牌是 2。摸牌过程中，谁摸到 2 都可以亮出来，把那张 2 的花色定成主。发到第 59 张牌时，北家摸到 ♣2，亮了。没人有一对 2，也没人有一对王，反不了，于是梅花做主。

这是整盘的第一局，谁亮的主算数谁坐庄，所以北家坐庄。南北是庄家方，东西是闲家（也叫抓分方）。谁能反主、怎么反，看[亮主攻略](/zh/guides/declaring-trump)。

## 先弄清哪些牌是主

主牌不只是梅花。从大到小依次是：大小王，所有级牌，最后才是主花色的牌：

```cards
kind: ladder
trump: C
rank: 2
caption: 这局打 2，梅花是主，108 张里有 36 张主。
```

新手常在两处出错。第一，黑桃、红桃、方块的 2 都是主，不算各自的花色。第二，所有主牌算同一门：别人出主，你手里的 ♥2 就得跟。上面可以换主花色、换级牌，看看顺序怎么变。

有一种情况老手也会一愣。打 A 的时候，主花色的 A 本身就是级牌，所以主花色里剩下最大的是 K：

```cards
cards: HA | SA CA DA | HK HQ HJ
check: order
trump: H
rank: A
labels: ♥A | 副 A，一样大 | 然后才是 ♥K、♥Q……
sep: >
caption: 红桃做主、打 A：先是 ♥A，然后是另外三门的 A，再往下才是 ♥K。
```

## 庄家拿底、埋底

北家把 8 张底牌拿到手里，变成 33 张，再任选 8 张埋回去（埋底，也叫扣底），这 8 张就是新的底牌。

```cards
cards: SA HK HJ D2 CK H9 D3 SK | S3 D3 H4 H6 DJ DQ D5 SK
labels: 北家拿到的底牌 | 北家埋下的牌
caption: 北家埋了 ♦5 和 ♠K，15 分。先记着，最后一轮用得上。
```

底里的分，闲家赢了最后一轮才拿得到，而且要翻倍。埋分就是赌最后一轮归自己。怎么埋，看[埋底攻略](/zh/guides/burying-the-kitty)。

## 出牌、跟牌、谁大谁拿

庄家先出。北家出 ♠A，其他三家有黑桃就必须跟黑桃，♠A 最大，这一轮归北家。每一轮谁赢，下一轮谁先出。

最先要记住的规矩就一条：**出什么门，跟什么门，有就得跟。**这门没了才可以随便出：出主是毙（也叫杀），出别的副牌是垫。

第三轮北家出对子 ♥J♥J。东家有 ♥A♥A，一对管上。南家红桃只剩 ♥Q 和 ♥K，没有对子，只能两张都跟出去，♥K 的 10 分就让闲家拿走了：

```cards
kind: play
names: 北家 | 东家 | 南家 | 西家
seats: N E S W
holds: HK HJ HJ H9 H9 H7 H7 | HA HA HQ H10 H10 H5 | HK HQ | H8 H8 H6 H5 H4 H3 H3
plays: HJ HJ | HA HA | HK HQ | H3 H3
trump: C
rank: 2
winner: 2
attack: 2 4
tally: 0 10
from: 121 2
say: 北家出一对 ♥J♥J。 | 东家有更大的红桃对子 ♥A♥A，管上。 | 南家有红桃，但没有红桃对子，两张红桃都得出：♥Q 和 ♥K。 | 西家也得跟对子，出最小的 ♥3♥3。 | 东家的 ♥A♥A 最大。
caption: 首家出对子：你有这门的对子就得出对子，没有就出这门的牌。
```

别人出对子或拖拉机，你有这门的对子、拖拉机就必须跟；没有，也得先出这门的牌。各种情况都在[对子、拖拉机和甩牌](/zh/guides/pairs-tractors-throws)里。

## 5、10、K 是分牌

只有三种牌有分：5 是 5 分，10 和 K 各 10 分，两副牌一共 200 分。

闲家赢的每一轮，里面的分都归闲家。庄家方赢的不算分，只是不让闲家拿到。闲家拿够 80 分才算赢。

## 没这门了就毙

第四轮东家把 ♠A 和 ♠K 一起出：两张单张，不成对。像这样把同一门的几手牌并在一起出，就是甩牌。另一张 ♠A 第一轮已经出了，没人管得上 ♠K，所以甩成了。北家黑桃已经没了，用两张主毙：

```cards
kind: play
names: 东家 | 南家 | 西家 | 北家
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
say: 东家甩 ♠A 和 ♠K。另一张 ♠A 已经出过，没人管得上 ♠K。 | 南家跟两张黑桃。甩的是单张，不用跟对子。 | 西家跟两张黑桃。 | 北家黑桃没了，用 ♣3♣3 毙，牌型对上就行，挑最小的。 | 甩的是两张单张，任意两张主都能毙，北家这一轮最大。
caption: ♠K 的 10 分没让闲家拿到。
```

下一轮北家出 ♥K，这时它已经是外面最大的红桃。南家红桃出完了，还是用 ♣K 毙了。这一轮 20 分，闲家一分没拿到，不过靠的不是这一毙：北家的 ♥K 本来就赢。

## 甩牌，一步一步讲

甩牌就是把同一门里的好几手牌一次出掉：单张、对子、拖拉机，随便凑。单出一张、一对或一个拖拉机，本身就是一手，别人管得上也照样能出，大不了这一轮归他。甩牌不一样：**其他三家，包括你的对家，只要有人能用这门的牌管上其中任何一手，就甩不成。**只能毙、不能用这门的牌管的，不算。

### 甩牌失败

有人管得上，甩牌就失败。你只能出被管住的那一手（不止一手被管住，就出最小的：单张比对子小，对子比拖拉机小），其余的收回手里。你想甩什么，全桌都看见了。

```cards
kind: play
names: 东家 | 南家 | 西家 | 北家
seats: E S W N
attempt: SA SQ SQ
holds: SA SQ SQ S5 | SK SK S7 | S9 S8 S3 | SJ S10 S4
plays: SQ SQ | SK SK | S8 S3 | SJ S4
trump: C
rank: 2
winner: 2
attack: 1 3
fail: 南家有 ♠K♠K，管得上那对 Q，甩牌失败。东家只能出 ♠Q♠Q，♠A 收回手里。
say: 东家想把 ♠A 和 ♠Q♠Q 一起甩出去。 | 南家用 ♠K♠K 管上。 | 西家没有黑桃对子，随便跟两张黑桃。 | 北家也没有对子。 | 南家的 ♠K♠K 最大。在本站，罚的只是被迫出这一手，不另扣分。
caption: 甩牌失败：♠A 没人管得上，那对 Q 有人管得上。不少地方还要罚分，常见的是每张 10 分，本站不罚。
```

### 怎么跟甩牌

跟甩牌，首家出几张你就跟几张，有这门就出这门。**甩的牌里有几对，你就得跟几对；对子不够，有几对跟几对。**拖拉机按里面的对子数算。

```cards
kind: play
names: 东家 | 南家 | 西家 | 北家
seats: E S W N
holds: SA SA SK S6 | SQ SQ S9 S4 | S10 S10 S7 S3 | SJ S8 S5
plays: SA SA SK | SQ SQ S4 | S10 S10 S3 | SJ S8 S5
trump: C
rank: 2
winner: 1
attack: 1 3
say: 东家甩 ♠A♠A♠K：一对加一张。只有 A 能管 K，两张 A 都在东家手里，甩牌成立。 | 甩的牌里有一对，南家就得跟一对：♠Q♠Q，再加一张黑桃。出 ♠Q♠9♠4 不行。 | 西家唯一的对子是 ♠10♠10，只能把两张 10 跟进去，再加 ♠3。 | 北家正好三张黑桃，全出。 | 东家的甩牌最大。
caption: 甩一对，就得跟一对。这一轮 35 分归了闲家。
```

### 主牌也能甩

主牌一样可以甩。别人甩主，大家都得跟主，有对子照样要跟对子。

```cards
kind: play
names: 北家 | 东家 | 南家 | 西家
seats: N E S W
holds: BJ BJ LJ CA C4 | H2 C9 C5 C5 | CK C10 C6 | C7 C3 D4
plays: BJ BJ LJ | C9 C5 C5 | CK C10 C6 | C7 C3 D4
trump: C
rank: 2
winner: 1
attack: 2 4
say: 北家甩一对大王加一张小王。那对大王没人管得上；能管小王的只有大王，而两张大王都在北家手里。 | 东家得跟一对主：♣5♣5，再加 ♣9。 | 南家没有主对子，跟三张主，顺手把 20 分送进北家稳赢的这一轮。 | 西家只有两张主，全出，再垫一张 ♦4。 | 北家最大。
caption: 小王敢甩，只因为两张大王都在北家手里。
```

最后一轮甩牌，底分能翻好几倍，看[难题精选 5](/zh/guides/tough-last-trick-throw)。

## 最后一轮和底牌

进最后一轮之前，闲家只有 40 分，离 80 还远。每人只剩一张牌，北家剩的是一张小主 ♣5：

```cards
kind: trick
names: 北家 | 东家 | 南家 | 西家
plays: C5 | SQ | DJ | H2
trump: C
rank: 2
winner: 4
winlabel: 这一轮最大
notes: | | | 抠底 +30
caption: ♥2 是主，比 ♣5 大。西家赢下最后一轮，闲家抠底。
```

西家的 ♥2 是级牌，属于主，比所有普通梅花都大。闲家赢了最后一轮，就是抠底成功：底里 15 分，最后一轮首家出的是单张，乘 2。要是出的是对子，就乘 4。这一轮本身的 5 分加上底里的 30 分，闲家从 40 分变成 75 分。

## 算分、升级

75 分，差 5 分不到 80，庄家方守住了，升一级：

```cards
kind: levels
from: 2
to: 3
team: 南北
caption: 闲家 40 到 75 分，庄家方升 1 级；不到 40 分升 2 级；一分没拿到（光头）升 3 级。
```

庄家方赢，下一局由庄家的对家坐庄，也就是南家，打南北的级：3。要是闲家拿到 80 分，就换闲家上台；拿到 120 分以上，闲家还能升级。完整的对照表在[计分与升级](/zh/guides/scoring-and-levels)，哪一局都可以用[算分器](/zh/guides/score-calculator)算一遍。

哪一队先打到 A，坐庄时再把 A 打过，就赢下整盘。

## 轮到你了

四道题。梅花做主，打 2。先选，再看答案。

```cards
kind: quiz
trump: C
rank: 2
ask: 西家出 ♠Q♠Q。你出哪两张？
names: 西家
plays: SQ SQ
hand: SK SJ S3 S3 H4 D9
options: SJ SK | S3 S3 | S3 SK
legal: no | yes | no
answer: 2
why: 你手里有黑桃对子，就必须出对子，哪怕 ♠3♠3 管不上。手里没有黑桃对子，才可以出两张不成对的黑桃。
```

```cards
kind: quiz
trump: C
rank: 2
ask: 东家出 ♦J，你的对家南家用 ♦A 管上，西家跟 ♦4。你最后一个出，方块已经没了。出什么？
names: 东家 | 南家 | 西家
plays: DJ | DA | D4
hand: C8 C3 HK H6 S10 S4
options: C3 | HK | S4
legal: yes | yes | yes
wins: 4 | 2 | 2
answer: 2
why: 对家的 ♦A 已经最大，你后面没人了，这一轮稳了，把 ♥K 垫进去：10 分留在自己这边。毙了也不多赢一分，还白搭一张主。
```

```cards
kind: quiz
trump: C
rank: 2
ask: 一张 ♠A 已经出过了。你先出，手里有 ♠A ♠K♠K ♠7。哪种甩法一定能成？
hand: SA SK SK S7
gone: SA
options: SA SK SK | SK SK S7 | SA S7
stands: yes | no | no
answer: 1
why: ♠A 没人管得上；能管 ♠K♠K 的只有 ♠A♠A，可一张 A 已经出了，凑不成对，所以 ♠A♠K♠K 不管别人拿什么都甩得成。另外两种可能甩不成：只要别家有一张比 ♠7 大的黑桃（♠8 到 ♠Q），甩牌就失败，你只能单出一张 ♠7。
```

```cards
kind: quiz
trump: C
rank: 2
ask: 东家甩 ♠A♠A♠K，甩成了。你出什么？
names: 东家
plays: SA SA SK
hand: SQ SQ S9 S4 C5 C3 C3 H7
options: SQ S9 S4 | SQ SQ S4 | C3 C3 C5
legal: no | yes | no
answer: 2
why: 甩的牌里有一对，你就得跟一对黑桃：♠Q♠Q，再加一张黑桃。手里还有黑桃，就不能毙。
```

## 这局值得记住的三件事

- 北家埋的 15 分差点送掉这一局。不算抠底，闲家只有 45 分。
- 底里有分的时候，庄家要给最后一轮留一张大牌保底。北家提前一轮把大王打了出去，最后手里只剩 ♣5。
- 第四轮北家那一毙，就保住了 10 分。哪门出完了（绝门），别人被迫跟出来的 10 和 K，你用主就能收走。

接着看：[速查表](/zh/guides/cheat-sheet)，[对子、拖拉机和甩牌](/zh/guides/pairs-tractors-throws)里的全部跟牌规矩，还有拿真实牌局出题的[难题精选](/zh/guides/toughest-decisions)。
