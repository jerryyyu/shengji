/// <reference types="node" />
// The static site pages' frame, as strings: the stylesheet the guides and the
// rules inline (the app's tokens, chrome.css and site.css), and the header and
// footer every site page shares. guides/site.ts builds the pages with it.
import { readFileSync } from "node:fs";
import type { Lang } from "../guides/cards.ts";

const read = (rel: string) => readFileSync(new URL(rel, import.meta.url), "utf8")
  .replace(/\/\*[\s\S]*?\*\//g, "").replace(/[ \t]+$/gm, "").replace(/\n{2,}/g, "\n");

/** Everything a site page takes from the app's look, comments stripped. */
export const SITE_CSS = ["../tokens.css", "./chrome.css", "./site.css"].map(read).join("");

/** The header tab a page sits under: the lit tab is the way up. */
export type SiteTab = "guides" | "rules" | "ladder";

const L = {
  en: {
    htmlLang: "en", mark: "升级", markLang: "zh-Hans", play: "Play", guides: "Guides", rules: "Rules", ladder: "Bot ladder",
    privacy: "Privacy policy", terms: "Terms of use", toc: "On this page", sections: "Sections", pages: "Pages", policies: "Policies", languages: "Languages",
    note: "Automated play is not allowed at human tables: AI agents and other automated clients must not join, queue for or play games there. Bots play on the [bot ladder](/ladder) instead. Reading these pages is fine. See [llms.txt](/llms.txt).",
  },
  zh: {
    htmlLang: "zh-Hans", mark: "升级", markLang: "zh-Hans", play: "打牌", guides: "攻略", rules: "规则", ladder: "机器人排行",
    privacy: "隐私政策", terms: "使用条款", toc: "目录", sections: "栏目", pages: "页面", policies: "政策", languages: "语言",
    note: "人类牌桌禁止自动化对局：AI 代理和其他自动化程序不得加入、排队或进行游戏。机器人请到[机器人排行](/ladder)对局。阅读这些页面不受限制。详见 [llms.txt](/llms.txt)。",
  },
  hant: {
    htmlLang: "zh-Hant", mark: "升級", markLang: "zh-Hant", play: "打牌", guides: "攻略", rules: "規則", ladder: "機器人排行",
    privacy: "隱私政策", terms: "使用條款", toc: "目錄", sections: "欄目", pages: "頁面", policies: "政策", languages: "語言",
    note: "人類牌桌禁止自動化對局：AI 代理和其他自動化程式不得加入、排隊或進行遊戲。機器人請到[機器人排行](/ladder)對局。閱讀這些頁面不受限制。詳見 [llms.txt](/llms.txt)。",
  },
} as const;

/** Each language's name, written in that language, for the footer's switch. */
export const LANG_NAMES: Record<Lang, string> = { en: "English", zh: "简体中文", hant: "繁體中文" };

/** The rules page in each language. */
export const RULES_PATHS: Record<Lang, string> = { en: "/rules", zh: "/rules/zh", hant: "/rules/zh-hant" };

const TAB_PATHS: Record<SiteTab, Record<Lang, string>> = {
  guides: { en: "/guides", zh: "/zh/guides", hant: "/zh-hant/guides" },
  rules: RULES_PATHS,
  ladder: { en: "/ladder", zh: "/ladder", hant: "/ladder" },
};
const TABS: readonly SiteTab[] = ["guides", "rules", "ladder"];

/** `[text](/path)` links in already-plain text, the text escaped. */
export function inlineLinks(text: string): string {
  return text.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/\[([^\]]+)\]\((\/[^)]+)\)/g, '<a href="$2">$1</a>');
}

/** The header: the mark goes home, Play is the one gold, and the tabs; the
 *  lit tab is marked current only on the page it opens. */
export function siteHeader(lang: Lang, tab: SiteTab, atTab: boolean): string {
  const t = L[lang];
  const tabs = TABS.map((k) => {
    const on = k === tab;
    const current = on && atTab ? ' aria-current="page"' : "";
    return `<a class="topbar-tab${on ? " on" : ""}" href="${TAB_PATHS[k][lang]}"${current}>${t[k]}</a>`;
  });
  return `<header class="site-top">
<a class="site-mark" href="/"><b lang="${t.markLang}">${t.mark}</b><span>SHENG JI</span></a>
<a class="btn gold" href="/">${t.play}</a>
<nav class="topbar-tabs" aria-label="${t.sections}">${tabs.join("")}</nav>
</header>`;
}

/** One line of a contents list; without an id, a heading over the lines after it. */
export function contentsLine([id, title]: readonly [id: string, title: string]): string {
  return id ? `<li><a href="#${id}">${title}</a></li>` : `<li class="hp-grp">${title}</li>`;
}

/** The contents list a desktop shows beside an article (site.css), from its
 *  sections' ids and escaped titles; none where there are too few to list. */
export function sideToc(lang: Lang, items: readonly (readonly [id: string, title: string])[]): string {
  if (items.length < 3) return "";
  const links = items.map(contentsLine);
  return `<nav class="site-side" aria-label="${L[lang].toc}"><b>${L[lang].toc}</b><ol>\n${links.join("\n")}\n</ol></nav>`;
}

/** The footer: the site's pages, the policies, each language's version of
 *  this page (`langs`, this one first among equals), and the bot note. */
export function siteFooter(lang: Lang, tab: SiteTab, langs: ReadonlyArray<readonly [Lang, string]>): string {
  const t = L[lang];
  const pages = [`<a href="/">${t.play}</a>`, ...TABS.map((k) => `<a${k === tab ? ' class="here"' : ""} href="${TAB_PATHS[k][lang]}">${t[k]}</a>`)];
  const switcher = langs.map(([l, href]) => l === lang
    ? `<a class="here" href="${href}" aria-current="page">${LANG_NAMES[l]}</a>`
    : `<a href="${href}" hreflang="${L[l].htmlLang}" lang="${L[l].htmlLang}">${LANG_NAMES[l]}</a>`);
  return `<footer class="site-foot">
<nav aria-label="${t.pages}">${pages.join("")}</nav>
<nav aria-label="${t.policies}"><a href="/privacy">${t.privacy}</a><a href="/terms">${t.terms}</a></nav>
<nav aria-label="${t.languages}">${switcher.join("")}</nav>
<p>${inlineLinks(t.note)}</p>
</footer>`;
}
