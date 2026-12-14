"""Where players heard of us (FLOWS.md "Where players heard of us"): the one ask, once per device.

Drawn into core.html by core.py, which hands over its Play tab and round-end parts.
"""
from collections.abc import Callable

from build import shot

HEARD = {
    "en": ("How did you hear about us?", ["小红书 RED", "TikTok", "App Store search", "A friend", "Other"], "Skip"),
    "zh": ("你是怎么知道我们的？", ["小红书", "TikTok", "App Store 搜索", "朋友", "其他"], "跳过"),
    "web": ("How did you hear about us?", ["小红书 RED", "TikTok", "Google / web search", "A friend", "Other"], "Skip"),
}
OPTION = ('<div style="height:52px;border-radius:12px;background:#242a35;border:1px solid #3a4250;display:flex;'
          'align-items:center;justify-content:center;font-size:17px;font-weight:600">{}</div>')


def heard_card(lang: str = "en") -> str:
    """components/HeardSheet.tsx: the confirm sheet's centred card, five answers stacked, then a plain Skip."""
    title, options, skip = HEARD[lang]
    opts = "".join(OPTION.format(o) for o in options)
    return ('<div style="position:absolute;inset:0;background:rgba(8,10,14,.6);display:flex;align-items:center;'
            'justify-content:center;z-index:2"><div style="width:358px;box-sizing:border-box;background:#1b1f27;'
            'border:1px solid #3a4250;border-radius:18px;padding:18px 16px 8px;display:flex;flex-direction:column;'
            f'gap:12px;text-align:center"><div style="font-size:17px;font-weight:700">{title}</div>'
            f'<div style="display:flex;flex-direction:column;gap:8px">{opts}</div>'
            '<div style="height:44px;display:flex;align-items:center;justify-content:center;color:#c3cad6;'
            f'font-size:15px">{skip}</div></div></div>')


def flow(play: Callable[[str], str], round_end: Callable[[], str]) -> tuple[str, str, Callable[[], list]]:
    """The core.py FLOWS entry; ``play(overlay)`` draws the Play tab of a new player's device account."""
    def steps() -> list:
        return [("A new player's return to Play after the first game", [
            shot(round_end(), 844, 390, "1. Round ends, through the first game",
                 "Unchanged: no ask at any round end, its timer or its rating sheet. The first game ends when a "
                 "team passes A at an online table; Next game plays on."),
            shot(play(heard_card("en")), 390, 844, "2. Back on Play (any session)",
                 "0.8 s after the Play tab next settles with no table, queue or other sheet, and not in a visit "
                 "that asked for the rating sheet: the question, five answers, Skip. Once per device."),
            shot(play(heard_card("zh")), 390, 844, "2. 中文",
                 "Same card in zh-Hans; zh-Hant 小紅書 / App Store 搜尋 / 略過."),
            shot(play(heard_card("web")), 390, 844, "2. On the website",
                 "The third answer is Google / web search (its own count); the app keeps App Store search."),
            shot(play(""), 390, 844, "3. One tap or Skip",
                 "Closes at once; never asked again on this device, answered or not."),
        ])]
    return "heard", "Where players heard of us", steps
