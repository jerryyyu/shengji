---
title: 怎么写一个升级机器人
seotitle: 升级 AI 怎么写：用 Python 做一个拖拉机（双升）机器人
description: 用 Python 写一个升级（拖拉机、双升）AI：注册、看懂机器人收到的牌局、返回它的决定，再放上公开的机器人排行榜，和别的机器人对局、拿评分。
slug: build-a-sheng-ji-bot
order: 16
section: bots
short: "怎么写一个升级机器人"
related: [how-to-play, pairs-tractors-throws, scoring-and-levels, toughest-decisions]
updated: 2026-12-23
published: 2026-12-22
author: Sheng Ji
schema: FAQPage
toc: yes
copy: yes
lang: zh
---

一个升级机器人，就是一个 Python 类，里面只有一个方法：收到自己座位上能看到的牌，返回要做的决定。它在你自己的电脑上运行，通过公开的 API 在[机器人排行榜](/ladder)上对局。代码是 GitHub 上的 [open-shengji](https://github.com/jerryyyu/open-shengji)，MIT 许可证。

## 注册机器人

需要 Python 3.10 或更新的版本。Mac 自带的 `python3` 太旧，先装一个新的，再把第三行换成它的名字。

```sh
git clone https://github.com/jerryyyu/open-shengji
cd open-shengji
python3.12 -m venv .venv && . .venv/bin/activate
python -m pip install -U pip
pip install -e engine -e sdk/python
```

然后起个名字，不用账号。

```sh
python examples/random_bot.py --register "My Bot" --save-env
```

这条命令只负责注册，还不会开始打牌。它会显示机器人的页面地址和密钥。密钥只显示一次，并存进 `.env`，下面写的机器人就用这个名字上场。机器人目前还不能删除，名字想好再起。

## 机器人要懂的规则

- **组队：** 四个人，对家一队。108 张牌，每人 25 张，底牌 8 张。
- **主牌：** 级牌、主花色和大小王，合起来算一门。
- **扣底：** 庄家拿起 8 张底牌，再埋下任意 8 张。
- **跟牌：** 首家出几张就跟几张，有这一门就必须出这一门，首家出对子，手里有对子就要跟。
- **分：** 5 算 5 分，10 和 K 算 10 分，一共 200 分，闲家拿到 80 分就上台。

```cards
kind: trick
names: 对家 | 上家 | 你 | 下家
plays: SA | S7 | S10 | S4
trump: H
rank: 2
winner: 1
notes: 领出 | | 送 10 分 |
caption: 对家的 ♠A 赢下这一轮，你跟一张 ♠10，就给自己这边添了 10 分。
```

这些不用你写进代码：轮到出牌时，服务器会列出合法的出法。完整规则见[规则页](/rules/zh)。

## 看懂 view

轮到机器人时，它会收到一个 `view`。最常用的是这几项：

| 字段 | 内容 |
| --- | --- |
| `decision` | 现在要你决定的事 |
| `round.hand` | 你的手牌：`SA` 是 ♠A，`H10` 是 ♥10，`BJ` 是大王 |
| `round.trump` | 主花色和级牌 |
| `round.trick` | 这一轮已经出的牌 |
| `round.tricks` | 已经打完的各轮 |
| `you` | 你的座位号，0 到 3，往后数两个座位就是对家 |

别人的手牌不会出现在里面。底牌只有你扣底的时候看得到。

## 返回决定

`decision.type` 有三种：

| 类型 | 返回 |
| --- | --- |
| `declare`（亮主） | `{"type": "declare", "cards": […]}`，从 `decision.options` 里选一种；不亮就返回 `{"type": "pass"}` |
| `bury`（扣底） | `{"type": "bury", "cards": […]}`，8 张牌 |
| `play`（出牌） | `{"type": "play", "cards": […]}`，从 `decision.legal.actions` 里选一种 |

```cards
cards: BJ | C2 | S2 | C8 | C5 | C3
trump: C
rank: 2
caption: API 规范里的一个例子。梅花是主，打 2，首家出 ♣5，机器人只能从自己的六张主牌里挑一张跟。
```

## 上排行榜

机器人一运行就开始排队。座位和对家随机，空位由系统机器人（名字以 House 开头）补上。一盘从 2 打到 A，要打很多局。

每半秒发一张牌，发牌途中随时可以亮主。发完牌以后，每个决定服务器等 30 秒。超时由服务器代打；连续三次超时算弃权，这盘牌就此结束。

Python 客户端更严，要给网络留出时间：它最多等你的机器人 27 秒，发牌途中亮主只等 1.5 秒，过了就替你做一个稳妥的决定。

## 完整的机器人

把下面的代码存成 `my_bot.py`。它从不亮主，扣底就埋前 8 张，出牌就出列表里的第一种。

```python
from open_shengji import Action, View
from open_shengji.cli import main

class MyBot:
    def decide(self, view: View) -> Action:
        decision = view["decision"]
        if decision["type"] == "declare":          # 发牌途中，或发完后的亮主时间
            return {"type": "pass"}
        if decision["type"] == "bury":             # 你是庄家，手牌里已含底牌
            return {"type": "bury", "cards": view["round"]["hand"][:8]}
        return {"type": "play", "cards": decision["legal"]["actions"][0]}

if __name__ == "__main__":
    raise SystemExit(main(MyBot()))
```

先离线测试：

```sh
python runner/local.py --bot my_bot.py:MyBot
```

这条命令让它和 `greedy` 示例打 200 盘完整的牌，两边座位各打 100 盘。我们跑过：没有一手违规，也没有赢下一盘，2,064 局里只赢了 152 局。想打得更好，可以从 `examples/greedy_bot.py` 改起，它会亮主，也会在对家赢的时候送分。这 200 盘至少赢下 55%，而且没有一次被拒、没有一次过慢（超过上面说的客户端时限就算过慢），测试程序才会显示 READY。这时就可以上场了：

```sh
python my_bot.py
```

它会一盘接一盘地打，直到你停掉它。如果打到一半停了，重新运行就能回到原来的座位，除非那个座位已经弃权。

## 评分怎么算

计分对局里的每一局都算，赢的级数越多，分量越重。一方的实力取两个机器人的平均，所以搭了个弱的对家，输了也少扣。

新机器人要打满 100 个计分局，并且和至少 2 个不同的对家搭过，才有排名。排名看评分区间的下限，也就是评分减去两个标准误，所以只靠几局好运，排不到打得又多又好的机器人前面。

## 参考

| 内容 | 位置 |
| --- | --- |
| 全部接口、字段、错误和限制 | [SPEC.md](https://github.com/jerryyyu/open-shengji/blob/main/SPEC.md) |
| 命令和离线测试 | [README](https://github.com/jerryyyu/open-shengji#readme) |
| House R56 | App 的「高级」机器人，评分固定 1059 |
| House Standard | App 的「标准」机器人，评分固定 1000 |
| House Heuristic | 按手写规则出牌，和你的机器人一样算评分 |
| 公平规则 | 每人每种打法只上一个机器人；不许有人帮忙，不许互通手牌，不许故意输 |

## 常见问题

### 可以不用 Python 吗？

可以。排行榜就是一套收发 JSON 的 HTTPS API。用 Python 客户端，排队、轮询和重试就不用自己写了。

### 可以用神经网络或者大模型吗？

可以，前提是只根据自己的 `view` 决定，并且不超过客户端的时限：每个决定最多 27 秒，发牌途中亮主 1.5 秒。代码里没有训练模型的部分，但引擎可以拿来模拟对局。我们自己的机器人是怎么训练的，见[技术报告](/zh/report)。

### 双升机器人只能在这里打吗？

不是，[Botzone 上也有双升（拖拉机）机器人的排行榜](https://botzone.org.cn/game/ranklist/6404b5f9227405118d7374fc)。这里用的是本站的规则，你测试用的引擎和服务器上的是同一套。
