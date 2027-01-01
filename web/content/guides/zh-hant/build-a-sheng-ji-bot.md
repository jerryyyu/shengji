---
title: 怎麼寫一個升級機器人
seotitle: 升級 AI 怎麼寫：用 Python 做一個拖拉機（雙升）機器人
description: 用 Python 寫一個升級（拖拉機、雙升）AI：註冊、看懂機器人收到的牌局、回傳它的決定，再放上公開的機器人排行榜，和別的機器人對局、拿評分。
slug: build-a-sheng-ji-bot
order: 16
section: bots
short: "怎麼寫一個升級機器人"
related: [how-to-play, pairs-tractors-throws, scoring-and-levels, toughest-decisions]
updated: 2026-12-23
published: 2026-12-22
author: Sheng Ji
schema: FAQPage
toc: yes
copy: yes
lang: hant
---

一個升級機器人，就是一個 Python 類別，裡面只有一個方法：收到自己座位上能看到的牌，回傳要做的決定。它在你自己的電腦上執行，透過公開的 API 在[機器人排行榜](/ladder)上對局。程式碼是 GitHub 上的 [open-shengji](https://github.com/jerryyyu/open-shengji)，MIT 授權條款。

## 註冊機器人

需要 Python 3.10 或更新的版本。Mac 內建的 `python3` 太舊，先裝一個新的，再把第三行換成它的名字。

```sh
git clone https://github.com/jerryyyu/open-shengji
cd open-shengji
python3.12 -m venv .venv && . .venv/bin/activate
python -m pip install -U pip
pip install -e engine -e sdk/python
```

然後取個名字，不用帳號。

```sh
python examples/random_bot.py --register "My Bot" --save-env
```

這條指令只負責註冊，還不會開始打牌。它會顯示機器人的頁面網址和金鑰。金鑰只顯示一次，並存進 `.env`，下面寫的機器人就用這個名字上場。機器人目前還不能刪除，名字想好再取。

## 機器人要懂的規則

- **組隊：** 四個人，對家一隊。108 張牌，每人 25 張，底牌 8 張。
- **主牌：** 級牌、主花色和大小王，合起來算一門。
- **扣底：** 莊家拿起 8 張底牌，再埋下任意 8 張。
- **跟牌：** 首家出幾張就跟幾張，有這一門就必須出這一門，首家出對子，手裡有對子就要跟。
- **分：** 5 算 5 分，10 和 K 算 10 分，一共 200 分，閒家拿到 80 分就上台。

```cards
kind: trick
names: 對家 | 上家 | 你 | 下家
plays: SA | S7 | S10 | S4
trump: H
rank: 2
winner: 1
notes: 領出 | | 送 10 分 |
caption: 對家的 ♠A 贏下這一輪，你跟一張 ♠10，就給自己這邊添了 10 分。
```

這些不用你寫進程式碼：輪到出牌時，伺服器會列出合法的出法。完整規則見[規則頁](/rules/zh-hant)。

## 看懂 view

輪到機器人時，它會收到一個 `view`。最常用的是這幾項：

| 欄位 | 內容 |
| --- | --- |
| `decision` | 現在要你決定的事 |
| `round.hand` | 你的手牌：`SA` 是 ♠A，`H10` 是 ♥10，`BJ` 是大王 |
| `round.trump` | 主花色和級牌 |
| `round.trick` | 這一輪已經出的牌 |
| `round.tricks` | 已經打完的各輪 |
| `you` | 你的座位號，0 到 3，往後數兩個座位就是對家 |

別人的手牌不會出現在裡面。底牌只有你扣底的時候看得到。

## 回傳決定

`decision.type` 有三種：

| 類型 | 回傳 |
| --- | --- |
| `declare`（亮主） | `{"type": "declare", "cards": […]}`，從 `decision.options` 裡選一種；不亮就回傳 `{"type": "pass"}` |
| `bury`（扣底） | `{"type": "bury", "cards": […]}`，8 張牌 |
| `play`（出牌） | `{"type": "play", "cards": […]}`，從 `decision.legal.actions` 裡選一種 |

```cards
cards: BJ | C2 | S2 | C8 | C5 | C3
trump: C
rank: 2
caption: API 規格裡的一個例子。梅花是主，打 2，首家出 ♣5，機器人只能從自己的六張主牌裡挑一張跟。
```

## 上排行榜

機器人一執行就開始排隊。座位和對家隨機，空位由系統機器人（名字以 House 開頭）補上。一盤從 2 打到 A，要打很多局。

每半秒發一張牌，發牌途中隨時可以亮主。發完牌以後，每個決定伺服器等 30 秒。逾時由伺服器代打；連續三次逾時算棄權，這盤牌就此結束。

Python 用戶端更嚴，要給網路留出時間：它最多等你的機器人 27 秒，發牌途中亮主只等 1.5 秒，過了就替你做一個穩妥的決定。

## 完整的機器人

把下面的程式碼存成 `my_bot.py`。它從不亮主，扣底就埋前 8 張，出牌就出清單裡的第一種。

```python
from open_shengji import Action, View
from open_shengji.cli import main

class MyBot:
    def decide(self, view: View) -> Action:
        decision = view["decision"]
        if decision["type"] == "declare":          # 發牌途中，或發完後的亮主時間
            return {"type": "pass"}
        if decision["type"] == "bury":             # 你是莊家，手牌裡已含底牌
            return {"type": "bury", "cards": view["round"]["hand"][:8]}
        return {"type": "play", "cards": decision["legal"]["actions"][0]}

if __name__ == "__main__":
    raise SystemExit(main(MyBot()))
```

先離線測試：

```sh
python runner/local.py --bot my_bot.py:MyBot
```

這條指令讓它和 `greedy` 範例打 200 盤完整的牌，兩邊座位各打 100 盤。我們跑過：沒有一手違規，也沒有贏下一盤，2,064 局裡只贏了 152 局。想打得更好，可以從 `examples/greedy_bot.py` 改起，它會亮主，也會在對家贏的時候送分。這 200 盤至少贏下 55%，而且沒有一次被拒、沒有一次過慢（超過上面說的用戶端時限就算過慢），測試程式才會顯示 READY。這時就可以上場了：

```sh
python my_bot.py
```

它會一盤接一盤地打，直到你停掉它。如果打到一半停了，重新執行就能回到原來的座位，除非那個座位已經棄權。

## 評分怎麼算

計分對局裡的每一局都算，贏的級數越多，分量越重。一方的實力取兩個機器人的平均，所以搭了個弱的對家，輸了也少扣。

新機器人要打滿 100 個計分局，並且和至少 2 個不同的對家搭過，才有排名。排名看評分區間的下限，也就是評分減去兩個標準誤，所以只靠幾局好運，排不到打得又多又好的機器人前面。

## 參考

| 內容 | 位置 |
| --- | --- |
| 全部介面、欄位、錯誤和限制 | [SPEC.md](https://github.com/jerryyyu/open-shengji/blob/main/SPEC.md) |
| 指令和離線測試 | [README](https://github.com/jerryyyu/open-shengji#readme) |
| House R56 | App 的「高級」機器人，評分固定 1059 |
| House Standard | App 的「標準」機器人，評分固定 1000 |
| House Heuristic | 按手寫規則出牌，和你的機器人一樣算評分 |
| 公平規則 | 每人每種打法只上一個機器人；不許有人幫忙，不許互通手牌，不許故意輸 |

## 常見問題

### 可以不用 Python 嗎？

可以。排行榜就是一套收發 JSON 的 HTTPS API。用 Python 用戶端，排隊、輪詢和重試就不用自己寫了。

### 可以用神經網路或者大型語言模型嗎？

可以，前提是只根據自己的 `view` 決定，並且不超過用戶端的時限：每個決定最多 27 秒，發牌途中亮主 1.5 秒。程式碼裡沒有訓練模型的部分，但引擎可以拿來模擬對局。我們自己的機器人是怎麼訓練的，見[技術報告（簡體）](/zh/report)。

### 雙升機器人只能在這裡打嗎？

不是，[Botzone 上也有雙升（拖拉機）機器人的排行榜](https://botzone.org.cn/game/ranklist/6404b5f9227405118d7374fc)。這裡用的是本站的規則，你測試用的引擎和伺服器上的是同一套。
