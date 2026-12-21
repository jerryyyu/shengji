---
title: 难题精选：五个升级实战局面，逐一模拟检验
description: 从我们 AI 的对局里挑出的五个升级（拖拉机）难题：一次扣底、四次出牌。每种出法都模拟打完 256 局，每篇给出数字和道理。
slug: toughest-decisions
order: 10
section: tough
short: "五个局面，逐一检验"
related: [counting-cards, pairs-tractors-throws, burying-the-kitty, scoring-and-levels]
updated: 2026-11-25
published: 2026-11-25
author: Jerry Yu
lang: zh
---

五个局面都出自我们 AI 的自对弈，挑的是它和本站较简单的规则机器人意见不一的地方。每种出法都用同一个办法检验。

```cards
cards: D3 D3 D6 D6 D8 D8
labels: 最后六张牌，你先出
caption: 第 5 题。出一张方块、一对，还是六张一起甩？
```

## 怎么检验

- 每种出法模拟 256 局：看不到的牌重新分配 256 次，每次都和已出的牌一致，由规则机器人坐满四家打完这一局。唯一的例外在第 1 题（扣底）：有个对手亮主时亮过一张 ♥2，模拟没有把它算进去。
- 其中前 12 到 48 局，我们的主力 AI 也打了一遍，每题只比两种出法：它自己的和规则机器人的。五道题里，它判断的优劣都和 256 局的检验一致。其余出法它没打。

结果看平均升级数，从出牌一方算：本方升几级记正几，对方升几级记负几，再对所有牌局取平均。+1 就是平均每局本方升一级。机器人自己的评分还给赢局加半分，这里去掉了，只算升级。

检验只说明在那个局面里哪种出法最好，不是每手牌都适用的规律。说明不了的地方，每页都写明了。

## 五道题

1. [短门宁可带分也要埋绝](/zh/guides/tough-bury-short-suits)。你是庄家，无主，手里 33 张，埋哪 8 张？
2. [对家的甩牌稳了，把分垫上去](/zh/guides/tough-feed-partners-throw)。对家甩了五张，只有同牌型的主才毙得了。你垫什么？
3. [最后一家还管得上，就别送分](/zh/guides/tough-dont-feed-the-trick)。对家的 ♠10 暂时最大，外面还有一张更大的黑桃。
4. [大王留着守最后一轮](/zh/guides/tough-keep-the-big-jokers)。这一轮 10 分你稳拿，要不要拿？
5. [最后一轮，三对方块，全甩](/zh/guides/tough-last-trick-throw)。最后六张全是方块对子，底牌还没算。

```cards
kind: trick
names: 闲家 | 对家 | 闲家 | 你
plays: H5 H5 | H4 HQ | H7 H7 | BJ BJ
trump: NT
rank: 2
winner: 4
notes: | | | 一对大王
hint: 4
caption: 第 4 题。一对大王稳拿这一轮，但为这一轮花掉它们，平均要少升大约三分之二级。
```

想自己碰碰这样的局面，去[打一局](/)，和机器人练练。
