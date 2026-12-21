---
title: 難題精選：五個升級實戰局面，逐一模擬檢驗
description: 從我們 AI 的對局裡挑出的五個升級（拖拉機）難題：一次扣底、四次出牌。每種出法都模擬打完 256 局，每篇給出數字和道理。
slug: toughest-decisions
order: 10
section: tough
short: "五個局面，逐一檢驗"
related: [counting-cards, pairs-tractors-throws, burying-the-kitty, scoring-and-levels]
updated: 2026-12-05
published: 2026-12-05
author: Jerry Yu
lang: hant
---

五個局面都出自我們 AI 的自對弈，挑的是它和本站較簡單的規則機器人意見不一的地方。每種出法都用同一個辦法檢驗。

```cards
cards: D3 D3 D6 D6 D8 D8
labels: 最後六張牌，你先出
caption: 第 5 題。出一張方塊、一對，還是六張一起甩？
```

## 怎麼檢驗

- 每種出法模擬 256 局：看不到的牌重新分配 256 次，每次都和已出的牌一致，由規則機器人坐滿四家打完這一局。唯一的例外在第 1 題（扣底）：有個對手亮主時亮過一張 ♥2，模擬沒有把它算進去。
- 其中前 12 到 48 局，我們的主力 AI 也打了一遍，每題只比兩種出法：它自己的和規則機器人的。五道題裡，它判斷的優劣都和 256 局的檢驗一致。其餘出法它沒打。

結果看平均升級數，從出牌一方算：本方升幾級記正幾，對方升幾級記負幾，再對所有牌局取平均。+1 就是平均每局本方升一級。機器人自己的評分還給贏局加半分，這裡去掉了，只算升級。

檢驗只說明在那個局面裡哪種出法最好，不是每手牌都適用的規律。說明不了的地方，每頁都寫明了。

## 五道題

1. [短門寧可帶分也要埋絕](/zh-hant/guides/tough-bury-short-suits)。你是莊家，無主，手裡 33 張，埋哪 8 張？
2. [對家的甩牌穩了，把分墊上去](/zh-hant/guides/tough-feed-partners-throw)。對家甩了五張，只有同牌型的主才斃得了。你墊什麼？
3. [最後一家還管得上，就別送分](/zh-hant/guides/tough-dont-feed-the-trick)。對家的 ♠10 暫時最大，外面還有一張更大的黑桃。
4. [大王留著守最後一輪](/zh-hant/guides/tough-keep-the-big-jokers)。這一輪 10 分你穩拿，要不要拿？
5. [最後一輪，三對方塊，全甩](/zh-hant/guides/tough-last-trick-throw)。最後六張全是方塊對子，底牌還沒算。

```cards
kind: trick
names: 閒家 | 對家 | 閒家 | 你
plays: H5 H5 | H4 HQ | H7 H7 | BJ BJ
trump: NT
rank: 2
winner: 4
notes: | | | 一對大王
hint: 4
caption: 第 4 題。一對大王穩拿這一輪，但為這一輪花掉它們，平均要少升大約三分之二級。
```

想自己碰碰這樣的局面，去[打一局](/)，和機器人練練。
