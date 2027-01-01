# Guide style

Applies to every page under `web/content/guides/{en,zh,zh-hant}/`, the rules (`web/content/rules/{en,zh,zh-hant}.md`), the guide hubs (`web/src/guides/site.ts`), and the static intro in `web/index.html`. The aim is a page that reads as if an experienced player wrote it at the table, and that a stranger can check against the game.

## Voice

- Write as one player explaining to another: "you" in English, 你 in Chinese. Never 您.
- Open with the answer the searcher came for, or with a card example. Never with what the page is about to do.
- State a rule once, exactly, on the page that owns it (table below). Every other page states it in one clause and links to the owner.
- A claim is one of three kinds, and the reader can tell which: a rule of this site (the engine enforces it), a number (with its source), or a house rule elsewhere (say "at many tables" or "in Shandong", never "always" or "traditionally" without a source).
- Opinion is allowed when it is labelled and argued ("our list", "we'd lead the pair here because..."). Unlabelled superlatives are not.

## Banned (English)

Openers and closers: "Whether you're...", "In this guide/page we'll...", "This page walks through...", "Let's...", "Ready to...?", "Happy playing!", "Now you know...", "In summary", "To sum up", "The bottom line".

Filler: rich, vibrant, beloved, timeless, iconic, delve, dive into, deep dive, master (verb), unlock, elevate, journey, "a testament to", "game-changer", "takes it to the next level", seamless, crucial, essential (as filler), nuanced.

Constructions:
- "It's not X, it's Y" and "X, not Y" more than once a page. Name the thing; drop the foil unless readers commonly believe the foil.
- Rule-of-three lists that exist for rhythm. Two items or four are fine if that is the count.
- Em-dash chains. One dash per paragraph at most; prefer a full stop.
- A heading phrased as a question, unless it is the literal query people type ("What is the difference between Sheng Ji and Guandan?") and the first sentence answers it.
- "Pro tip:", "Note:", "Remember:" boxes holding the obvious.
- A caption that restates the paragraph above it. A caption says what the picture shows that the text does not.
- A closing "What this teaches" list that repeats the page. Keep it only if each line is a new consequence.
- Hedged non-claims: "can be", "may vary", "it depends" with no instance.
- Promises about future content ("coming soon", "these will come from real games").

## Banned (Chinese)

- 您, 让我们, 总而言之, 综上所述, 值得一提的是, 不难发现, 毋庸置疑, 无论你是新手还是老手, 快来, 赶快, 一起来, 小伙伴们, 干货, 绝绝子, 宝藏.
- Translationese: "X 是一个……的游戏" piled-up attributives; "对于……来说" at sentence start; "进行" + verb (进行出牌 → 出牌); 被 passives where an active verb works; "的" chains of three or more; English order of condition-after-result ("……，如果你有的话" → "有就……").
- 标题用问句 only when it is the literal search query (升级和掼蛋有什么区别？).
- Terms that only exist in translation: 王牌 for 主, 将牌 for 主, 无将 (bridge term) for 无主, 墩 for 轮 unless the page is about bridge.

## Sentences and paragraphs

- Simple thing, short sentence. A rule with conditions gets one sentence per condition, in the order the player meets them.
- Vary paragraph length on purpose: a one-line paragraph for the fact that surprises, three or four lines for a worked example. Never five paragraphs of the same shape in a row.
- Every paragraph must survive the question "what would the reader lose if this were cut?". Target: a rewrite is 20 to 40 percent shorter than the draft.
- Numbers as digits (80, 25 cards, ×4). Chinese uses digits for points and levels too (80 分、升 2 级).
- No emoji. No exclamation marks except in quoted speech.

## Examples

- Card example before the rule when the rule is about cards. Show the cards in a `cards` block; name them in text with suit symbols (♠K, ♥2♥2, ♣5).
- State the trump suit and level rank for every example, once, in the block (`trump:`, `rank:`) or in the sentence that introduces it.
- Worked numbers show the arithmetic: "15 buried × 4 = 60, so 40 becomes 100".
- Prefer a hand the engine actually dealt ("from a real hand") over an invented one, and say which it is.
- A diagram earns its place by showing order or position (a trick, a throw failing, a level climb). A row of cards that the sentence already lists is not a diagram.

## Facts and sources

- This site's rules are what `server/shengji/engine` does. Check every rule claim against it before publishing: declarations (`round.py` `_declaration_strength`), no-declaration flip (`finalize_declare`), kitty multiplier (`KITTY_MULTIPLIER × cards led`), levels (`game.py finish_round`: attackers take the deal at 80 and go up 1 at 120 and 1 more per further 40; defenders +1 at 40–75, +2 at 5–35, +3 at 0), next banker (defenders win: banker's partner; attackers win: the next seat), game win (defend a hand at A), failed throw (`legal.py`: the lowest beatable unit is forced, singles before pairs; no point penalty).
- A number from data names its sample and date. A number from bot play says which bot.
- A claim about other regions or history names a source or is cut. "Popular in X" needs one.

## Pages and what each owns

The rules page (`/rules`, `/rules/zh`, `/rules/zh-hant`) is the one reference: it states every rule once, with no walkthrough or advice. Its first four sections (card order, points, scoring, what beats what) are what a table looks up mid-game, below an open contents list on a phone. how-to-play teaches with one real hand, links there for lookups, and is linked from its first paragraph. A guide below owns the worked examples and the reasoning.

| Fact | Owner page | Elsewhere |
| --- | --- | --- |
| Deal, follow suit, trick basics | how-to-play | one clause + link |
| Pairs, tractors, throws, following them | pairs-tractors-throws | one clause + link |
| Level table, next banker, winning at A | scoring-and-levels | link; the calculator may repeat the table as output |
| Kitty multiplier arithmetic | scoring-and-levels | one sentence + link |
| Declaring and overcalling | declaring-trump | one clause + link |
| House rules and names | names-and-variants | link |

## The hub and the frame

Each guide's front matter names its hub `section` (`learn`, `better`, `tough` or `games`: Learn the game, Play better, Toughest decisions, Other card games) and a `short` row title for the hub and related lists. `title` and `seotitle` keep the search wording for the H1 and `<title>`; `short` is what a reader scans in a list: a few words, no colon, and for a puzzle no hint of its answer. The page frame (header, footer, the bot note) is `web/src/site/pages.ts`, shared with the rules pages; a guide never repeats it. A retired page's address moves with a 301 in `MOVED_PAGES` (`server/shengji/api/support.py`).

## Glossary

| English (preferred) | Avoid | 中文 (preferred) | 也说 / 注意 |
| --- | --- | --- | --- |
| Sheng Ji | Shengji, Sheng-Ji | 升级 | 打升级；两副牌的叫双升 |
| Tractor (the game) | | 拖拉机 | 北方多叫拖拉机 |
| 80 Points | Eighty Points | 八十分 | 80分 |
| Finding Friends | Find a Friend | 找朋友 | 多人多副牌的变体 |
| tractor (the combination) | consecutive pairs | 拖拉机 | 连对 |
| pair | double | 对子 / 一对 | |
| throw | dump, multi-play | 甩牌 | 甩失败；罚分 |
| banker | dealer, declarer | 庄家 | 坐庄；the banker's team 庄家方 |
| defenders (the banker's team) | | 庄家方 | 守方 |
| attackers | opponents | 闲家 | 打家；闲家拿到 80 分叫上台 |
| partner | teammate | 对家 | |
| level | rank (for the team's level) | 级 | 打几：打 7 |
| level rank, level card | trump rank | 级牌 | 主级牌 = level card of the trump suit |
| trump | | 主 / 主牌 | not 王牌, not 将牌 |
| side suit | plain suit, off-suit | 副牌 | 副牌花色 |
| jokers and level cards | permanent trumps | 常主 | |
| big joker / little joker | red/black joker, small joker | 大王 / 小王 | |
| no trump | no-trumps | 无主 | 打无主; not 无将 |
| declare (trump) | call, bid | 亮主 | 叫主 |
| overcall | outbid | 反主 | 有的地方叫反、压主 |
| kitty | widow, bottom | 底牌 | 底 |
| bury | discard | 埋底 | 扣底 in many regions means the same act; avoid it as a heading because 扣底/抠底 also name the attackers scoring the kitty |
| win the kitty (last trick, attackers) | | 抠底 | 挖底；底分翻倍 |
| kitty multiplier | | 底分翻倍 | 翻几倍 |
| lead | | 出牌 / 首家出 | 首家 |
| follow | | 跟牌 | 跟 |
| discard (when out of suit, not ruffing) | slough | 垫牌 | |
| ruff | trump in | 毙 | 杀、主杀 |
| overruff | | 盖毙 | |
| point cards (5, 10, K) | counters | 分牌 | |
| shut-out (attackers 0) | | 大光 | 光头；under 40 is 小光 |
| take the deal (attackers reach 80) | | 上台 | 庄家下台 |
| trick | round | 一轮 | 墩 only for bridge |

### Chinese terms on the zh pages

The zh pages follow this table. Where it is more specific than the one above (光头, 坐庄 not 当庄, 跟对子 not 欠对子, 收回手里), it wins for Chinese.

| English | Use | Notes |
|---|---|---|
| Sheng Ji / Tractor | 升级（拖拉机） | Also 八十分, 80分; give the other names once per page at most. |
| game / hand / trick | 一盘（整盘）/ 一局 / 一轮 | 一轮 is the site's word for a trick; do not use 一墩. |
| level, level rank, level card | 级 / 打 2、打 A / 级牌 | Trump-suit level card: 主级牌 or just ♥A; the others: 副级牌, 副 2. |
| trump, trump suit, side suit | 主、主牌 / 主花色 / 副牌 | "梅花做主"; no trump is 无主. |
| suit (as held) | 一门 | 这门、哪门、短门、绝门 (void). |
| jokers | 大王 / 小王 | Together 大小王. |
| declare trump / overcall | 亮主 / 反主 | |
| banker, banker's side | 庄家 / 庄家方 | To be banker: 坐庄 (not 当庄). |
| attackers | 闲家 | Alternative: 抓分方; name once. |
| attackers take over the deal | 上台 | Banker side losing it: 下台. |
| kitty | 底牌、底 | Points in it: 底分. |
| bury the kitty | 埋底 | Alternative: 扣底; name once. Avoid 扣底 next to 抠底 in one sentence. |
| attackers win the last trick and the kitty | 抠底 | Banker keeping a winner for it: 保底. |
| lead, leader | 出牌、先出 / 首家 | |
| follow suit | 跟牌、跟 | "有对子得跟对子"; never 欠对子. |
| beat (same suit) | 管上、管得上、管住 | Also 压; keep 管 on this site. |
| ruff | 毙 | Alternative: 杀; name once. Over-ruff: 盖毙. |
| discard (off suit) | 垫、垫牌 | Giving points to partner's trick: 垫分 when off suit, 送分 when following. |
| single / pair / tractor | 单张 / 对子、一对 / 拖拉机 | Not 单牌. Two-pair tractor: 两连对. |
| throw | 甩牌、甩 | 甩成了 / 甩不成 / 甩牌失败; a way of throwing: 甩法. |
| unit of a throw | 一手 | As in pairs-tractors-throws. |
| take back (failed throw) | 收回手里 | |
| point cards, points | 分牌 / 分 | 5、10、K; 200 分 in all; 80 分 to win. |
| zero points | 光头 | |
| go up a level | 升 1 级、升级 | Win the hand at A: 把 A 打过. |
| partner | 对家 | |
| bot | 机器人 | Fill a seat: 补位; 三缺一. |
| Get (App Store) | 获取 | Category: 游戏. |
| Replay / Back / Next / Play / Pause | 重播 / 上一步 / 下一步 / 播放 / 暂停 | |
| table of contents | 目录 | |

### Traditional Chinese (zh-hant) pages

Each zh-hant page, the rules included, is the zh page converted with OpenCC `s2twp` (Taiwan phrasing), then read through by hand. It keeps the zh guide's numbers, cards and Latin text in the same order (`test_guide_examples.py` compares them), so a zh edit is copied to zh-hant in the same change. The terms are the zh table's in Traditional characters (莊家、閒家、摳底、斃、墊牌、甩牌), with these differences:

| Simplified | Traditional | Why |
|---|---|---|
| 红桃 | 紅心 | Taiwan and Hong Kong name hearts 紅心; the app does too. |
| 获取 | 取得 | The App Store's Traditional Chinese button. |
| 高级机器人 | 高級機器人 | The app's difficulty label; not s2twp's 高階. |
| 算法 (scoring) | 算法 | Not s2twp's 演算法, which means a computer algorithm. |
| “ ” | 「 」 | Taiwan and Hong Kong quotation marks. |
| 锄大地、红心大战 | 鋤大地（大老二）、傷心小棧（紅心大戰） | Hong Kong and Taiwan names differ; give both at the first mention. |
| 大王、小王 | 大王、小王 | As in the app; how-to-play notes 大鬼、小鬼 once. |

Country and place names follow Taiwan usage (義大利、奈及利亞、澳洲). 台 is written 台, as in 上台.
