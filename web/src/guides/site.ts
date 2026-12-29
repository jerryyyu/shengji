// The /guides pages: every guide in web/content/guides/<dir>/<slug>.md becomes
// a static page under web/public/guides/ (English), web/public/zh/guides/
// (Simplified Chinese) or web/public/zh-hant/guides/ (Traditional Chinese),
// plus a hub per language and the guides' sitemap entries. A guide is written
// in all three unless its front matter says `langs: en`; an English-only page
// names no Chinese alternate and its language links go to the Chinese hubs.
// The rules, web/content/rules/<dir>.md, become /rules, /rules/zh and
// /rules/zh-hant the same way, in the same Markdown. The header, footer and look
// are every site page's (site/pages.ts); the hub groups the guides by section.
// scripts/build_guides.ts writes the files; --check and guides.test.ts compare
// them with the sources.

import { APP_STORE_URL } from "../appStore.ts";
import { APP_CARD_CSS, appCard } from "./appCard.ts";
import { EXAMPLE_CSS, EXAMPLE_JS, INTERACTIVE_CSS, QUIZ_JS, cardDefs, hasInteractive } from "./interactive.ts";
import { STEPS_CSS, STEPS_FIRST, hasSteps, numberSteps, stepsContents, stepsScript, trustBlock, type ContentsItem } from "./howto.ts";
import { SITE_ORIGIN } from "../siteOrigin.ts";
import { CALCULATOR_SLUG, calculatorHtml } from "./calculator.ts";
import { esc, resetIds, type Lang } from "./cards.ts";
import { COPY_CSS, copyPageButton, copyScript, pageMarkdown, withCodeCopy } from "./copyPage.ts";
import { PUZZLE_CSS, PUZZLE_HUB, favouredOptions, neutralTitle, puzzleBody, puzzleHubHtml, puzzleScript } from "./puzzle.ts";
import { GuideError, SECTIONS, parseFrontMatter, plain, render, type FrontMatter, type Heading, type Section } from "./markdown.ts";
import { RULES_PATHS, SITE_CSS, contentsLine, sideToc, siteFooter, siteHeader } from "../site/pages.ts";
import { tocScript } from "../site/tocCurrent.ts";
import { TOK } from "../tokens.ts";

export interface Source {
  /** Path under web/content/guides/, e.g. "en/how-to-play.md". */
  path: string;
  text: string;
}

export interface Guide {
  meta: FrontMatter;
  /** The source below its front matter. */
  source: string;
  html: string;
  headings: Heading[];
}

// No guide has art of its own: every page shares the site's link-preview image.
const IMAGE = `${SITE_ORIGIN}/og/preview.jpg`;
const IMAGE_ALT = "Four cards on a green card table: the ace of spades led and the big joker glowing gold as it wins the trick.";
const SITE_NAME = "Sheng Ji 升级";
/** The byline of a guide the site signs itself, rather than a person. */
export const SITE_AUTHOR = "Sheng Ji";
/** Safari's Smart App Banner, the same tag web/index.html carries. */
const APP_STORE_SMART_BANNER = `app-id=${/id(\d+)$/.exec(APP_STORE_URL)![1]}`;

export const LANGS: readonly Lang[] = ["en", "zh", "hant"];

export const GUIDE_DIRS: Record<Lang, string> = { en: "guides", zh: "zh/guides", hant: "zh-hant/guides" };

/** Each language's directory under web/content/guides/. */
export const CONTENT_DIRS: Record<Lang, string> = { en: "en", zh: "zh", hant: "zh-hant" };

/** The hreflang values each language's pages answer to. Traditional Chinese
 *  also names Taiwan and Hong Kong, since Google documents region codes as
 *  supported and the script subtag only as allowed. */
export const HREFLANGS: Record<Lang, readonly string[]> = { en: ["en"], zh: ["zh-Hans"], hant: ["zh-Hant", "zh-TW", "zh-HK"] };

export function guidePath(lang: Lang, slug?: string): string {
  const base = `/${GUIDE_DIRS[lang]}`;
  return slug ? `${base}/${slug}` : base;
}

/** The output file under web/public/ for a page path. */
export function outputFile(path: string): string {
  return `${path.slice(1)}/index.html`;
}

const T = {
  en: {
    htmlLang: "en", ogLocale: "en_US",
    home: "Home", hub: "Guides",
    rulesText: "The full rules", ladderText: "Bot ladder",
    related: "Related guides",
    toc: "On this page",
    hubTitle: "Sheng Ji (Tractor) Guides: Rules, Scoring and Strategy",
    hubH1: "Sheng Ji guides",
    hubSub: "How to play Sheng Ji (升级, Tractor), and how to play it well. Each guide covers one part of the game, with real hands.",
    hubDescription: "Learn Tractor (升级) from one real hand, then the details: declaring trump, burying the kitty, pairs and throws, a score calculator and five hard decisions.",
    sections: { learn: "Learn the game", better: "Play better", tough: "Toughest decisions", bots: "Build a bot", games: "Other card games" },
    updated: "Updated",
    by: "By ",
    sep: " · ",
  },
  zh: {
    htmlLang: "zh-Hans", ogLocale: "zh_CN",
    home: "首页", hub: "攻略",
    rulesText: "完整规则", ladderText: "机器人排行",
    related: "相关攻略",
    toc: "目录",
    hubTitle: "升级（拖拉机）攻略：规则、计分和技巧 | Sheng Ji",
    hubH1: "升级攻略",
    hubSub: "升级（拖拉机）怎么打、怎么打好。每篇讲一个环节，用真实的牌例说明。",
    hubDescription: "升级（拖拉机、八十分）从入门到进阶：一局完整牌例讲规则，亮主、埋底、拖拉机和甩牌、计分升级怎么算，还有 5 道难题。可在浏览器或 iPhone 免费玩。",
    sections: { learn: "学会规则", better: "打得更好", tough: "难题精选", bots: "写机器人", games: "其他纸牌游戏" },
    updated: "更新于",
    by: "作者：",
    sep: " · ",
  },
  hant: {
    htmlLang: "zh-Hant", ogLocale: "zh_TW",
    home: "首頁", hub: "攻略",
    rulesText: "完整規則", ladderText: "機器人排行",
    related: "相關攻略",
    toc: "目錄",
    hubTitle: "升級（拖拉機）攻略：規則、計分和技巧 | Sheng Ji",
    hubH1: "升級攻略",
    hubSub: "升級（拖拉機）怎麼打、怎麼打好。每篇講一個環節，用真實的牌例說明。",
    hubDescription: "升級（拖拉機、八十分）從入門到進階：一局完整牌例講規則，亮主、埋底、拖拉機和甩牌、計分升級怎麼算，還有 5 道難題。可在瀏覽器或 iPhone 免費玩。",
    sections: { learn: "學會規則", better: "打得更好", tough: "難題精選", bots: "寫機器人", games: "其他紙牌遊戲" },
    updated: "更新於",
    by: "作者：",
    sep: " · ",
  },
} as const satisfies Record<Lang, { sections: Record<Section, string> } & Record<string, unknown>>;

/** JSON for a <script> block: no "</" can close the element early. */
export function jsonLd(data: unknown): string {
  return JSON.stringify(data, null, 1)
    .replace(/</g, "\\u003c").replace(/>/g, "\\u003e").replace(/&/g, "\\u0026");
}

export const GUIDE_CSS = `
  :root { color-scheme: dark; }
${SITE_CSS}
  .prose > .lead { margin-top: 10px; }
  .prose > .byline { margin-top: 6px; }
  .red { color: ${TOK.guideRedInk}; }
  .aside { margin: 16px 0; padding: 12px 16px; border-radius: var(--r-m); background: var(--raised); }
  .table { overflow-x: auto; margin: 12px 0; border-radius: var(--r-m); background: var(--raised); }
  table { border-collapse: collapse; min-width: 100%; font-size: var(--fs-15); line-height: 1.45; }
  th, td { padding: 9px 12px; border-bottom: 0.5px solid var(--grp-line); text-align: left; vertical-align: top; color: var(--guide-label); }
  tbody tr:last-child > td { border-bottom: 0; }
  th { color: var(--text-dim); font-size: var(--fs-13); font-weight: 600; }
  /* On a phone a long second column would squeeze the first to a word, or one Chinese character, a line. */
  @media (max-width: 599px) { th:first-child:nth-last-child(2), td:first-child:nth-last-child(2) { min-width: 96px; } }
  .gv { margin: 18px 0; padding: 0; }
  .gv-svg { display: block; width: 100%; max-width: var(--gv-w); height: auto; border-radius: var(--r-l);
            background: radial-gradient(ellipse at 50% 35%, ${TOK.guideFeltHi} 0%, ${TOK.felt2} 60%, ${TOK.guideFeltLo} 100%); }
  .gv figcaption { margin-top: 6px; font-size: var(--fs-14); color: var(--text-dim); }
  .gv-anim .gv-p, .gv-anim .gv-win, .gv-anim .gv-back, .gv-anim .gv-stay, .gv-anim .gv-tl,
  .gv-anim .gv-lv, .gv-anim .gv-chg { animation-duration: 9s; animation-iteration-count: infinite;
                                      animation-timing-function: ease-out; animation-fill-mode: both; }
  .gv-trick .gv-p0 { animation-name: gv-p0; } .gv-trick .gv-p1 { animation-name: gv-p1; }
  .gv-trick .gv-p2 { animation-name: gv-p2; } .gv-trick .gv-p3 { animation-name: gv-p3; }
  .gv-trick .gv-win { animation-name: gv-win; }
  @keyframes gv-p0 { 0%, 3% { opacity: 0; transform: translateY(14px); } 8%, 92% { opacity: 1; transform: none; } 100% { opacity: 0; } }
  @keyframes gv-p1 { 0%, 14% { opacity: 0; transform: translateY(14px); } 19%, 92% { opacity: 1; transform: none; } 100% { opacity: 0; } }
  @keyframes gv-p2 { 0%, 25% { opacity: 0; transform: translateY(14px); } 30%, 92% { opacity: 1; transform: none; } 100% { opacity: 0; } }
  @keyframes gv-p3 { 0%, 36% { opacity: 0; transform: translateY(14px); } 41%, 92% { opacity: 1; transform: none; } 100% { opacity: 0; } }
  @keyframes gv-win { 0%, 48% { opacity: 0; } 54%, 92% { opacity: 1; } 100% { opacity: 0; } }
  .gv-throw .gv-back { animation-name: gv-back; } .gv-throw .gv-stay { animation-name: gv-stay; }
  .gv-throw .gv-tl { animation-name: gv-tl; }
  @keyframes gv-back { 0%, 30% { transform: translate(var(--dx), var(--dy)); } 50%, 100% { transform: none; } }
  @keyframes gv-stay { 0%, 30% { transform: translateX(var(--dx)); } 50%, 100% { transform: none; } }
  @keyframes gv-tl { 0%, 28% { opacity: 0; } 34%, 100% { opacity: 1; } }
  .gv-levels .gv-lv { animation-name: gv-lv; } .gv-levels .gv-chg { animation-name: gv-chg; }
  @keyframes gv-lv { 0%, 20% { transform: translateX(var(--dx)); } 55%, 100% { transform: none; } }
  @keyframes gv-chg { 0%, 52% { opacity: 0; } 60%, 100% { opacity: 1; } }
  @media (prefers-reduced-motion: reduce) { .gv-anim * { animation: none !important; } }
  .toc { margin: 18px 0; padding: 0 16px; border-radius: var(--r-m); background: var(--raised); font-size: var(--fs-15); }
  .toc-h { display: flex; align-items: center; min-height: 44px; font-weight: 600; color: var(--text); cursor: pointer; }
  .toc ol { margin: 0 0 12px; padding-left: 22px; columns: 2 220px; column-gap: 24px; }
  .toc li { margin: 2px 0; break-inside: avoid; }
${APP_CARD_CSS}`;

/** Code in a well that scrolls sideways, on the pages that show any; the
 *  look is the Build a bot page's (ladder.css). */
const CODE_CSS = `
  .prose pre.code { box-sizing: border-box; margin: 12px 0; padding: 12px 14px; overflow-x: auto; border: 1px solid var(--edge); border-radius: var(--r-m); background: var(--well); }
  .prose pre.code code { font-size: var(--fs-13); line-height: 1.55; white-space: pre; }
`;

const codeCss = (html: string) => (html.includes('<pre class="code">') ? CODE_CSS : "");

/** The parts a guide with `copy: yes` adds: the button under its byline, a
 *  Copy on each code block, and their look and script. */
function copyParts({ meta, html }: Guide): { button: string; html: string; css: string; script: string } {
  if (!meta.copy) return { button: "", html, css: "", script: "" };
  const { lang } = meta;
  return { button: copyPageButton(lang, guidePath(lang, meta.slug)), html: withCodeCopy(lang, html), css: COPY_CSS, script: copyScript(lang) };
}

function head(opts: {
  lang: Lang; title: string; description: string; url: string; alternates: readonly (readonly [string, string])[];
  ogTitle: string; ogType: string; ld: unknown; banner?: boolean; css?: string;
}): string {
  const banner = opts.banner === false ? "" : `<meta name="apple-itunes-app" content="${APP_STORE_SMART_BANNER}" />\n`;
  const alternates = opts.alternates
    .map(([hreflang, href]) => `<link rel="alternate" hreflang="${hreflang}" href="${href}" />`).join("\n");
  return `<!doctype html>
<html lang="${T[opts.lang].htmlLang}">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<meta name="theme-color" content="${TOK.page}" />
<meta name="color-scheme" content="dark" />
${banner}<title>${esc(opts.title)}</title>
<meta name="description" content="${esc(opts.description)}" />
<link rel="icon" type="image/svg+xml" href="/favicon.svg" />
<link rel="apple-touch-icon" href="/apple-touch-icon.png" />
<link rel="canonical" href="${opts.url}" />
${alternates}
<meta property="og:type" content="${opts.ogType}" />
<meta property="og:site_name" content="${esc(SITE_NAME)}" />
<meta property="og:url" content="${opts.url}" />
<meta property="og:title" content="${esc(opts.ogTitle)}" />
<meta property="og:description" content="${esc(opts.description)}" />
<meta property="og:image" content="${IMAGE}" />
<meta property="og:image:width" content="1200" />
<meta property="og:image:height" content="630" />
<meta property="og:image:alt" content="${esc(IMAGE_ALT)}" />
<meta property="og:locale" content="${T[opts.lang].ogLocale}" />
<meta name="twitter:card" content="summary_large_image" />
<meta name="twitter:title" content="${esc(opts.ogTitle)}" />
<meta name="twitter:description" content="${esc(opts.description)}" />
<meta name="twitter:image" content="${IMAGE}" />
<script type="application/ld+json">
${jsonLd(opts.ld)}
</script>
<style>${GUIDE_CSS}${opts.css ?? ""}</style>
</head>`;
}

/** Every (hreflang, absolute URL) pair for a page written in `langs`, the
 *  English page also standing as x-default. Each page of a set names the same
 *  list, its own URL included, so the alternates are reciprocal. */
export function alternateLinks(langs: readonly Lang[], slug?: string): [string, string][] {
  return alternatesOf(langs, (l) => guidePath(l, slug));
}

function alternatesOf(langs: readonly Lang[], pathOf: (lang: Lang) => string): [string, string][] {
  const out: [string, string][] = [];
  for (const l of LANGS) {
    if (langs.includes(l)) for (const h of HREFLANGS[l]) out.push([h, SITE_ORIGIN + pathOf(l)]);
  }
  out.push(["x-default", SITE_ORIGIN + pathOf("en")]);
  return out;
}

/** The page's header and footer (site/pages.ts): the Guides tab lit, and in
 *  the footer each language's version of the page (its hub when the guide is
 *  not written in that language). */
function frameTop(lang: Lang, atHub: boolean): string {
  return siteHeader(lang, "guides", atHub);
}

function frameFoot(lang: Lang, langs: readonly Lang[], slug?: string): string {
  const links = LANGS.map((l) => [l, slug !== undefined && langs.includes(l) ? guidePath(l, slug) : guidePath(l)] as const);
  return siteFooter(lang, "guides", links);
}

/** One row of a grouped list: the guide's short title, an optional dim line, a chevron. */
function row(href: string, label: string, dim?: string): string {
  const sub = dim === undefined ? "" : `<small>${esc(dim)}</small>`;
  return `<li><a class="grp-row${dim === undefined ? "" : " two"}" href="${href}"><span class="grp-label">${esc(label)}${sub}</span><span class="grp-value chev"></span></a></li>`;
}

function shortTitle(meta: FrontMatter): string {
  return plain(meta.short ?? meta.title);
}

function breadcrumbLd(lang: Lang, url: string, title?: string): unknown {
  const t = T[lang];
  const items: { "@type": string; position: number; name: string; item: string }[] = [
    { "@type": "ListItem", position: 1, name: t.home, item: `${SITE_ORIGIN}/` },
    { "@type": "ListItem", position: 2, name: t.hub, item: SITE_ORIGIN + guidePath(lang) },
  ];
  if (title) items.push({ "@type": "ListItem", position: 3, name: title, item: url });
  return { "@type": "BreadcrumbList", "@id": `${url}#breadcrumb`, itemListElement: items };
}

/** The FAQPage node: every ### question on the page with its first paragraph as the answer. */
function faqLd(lang: Lang, url: string, where: string, headings: Heading[]): unknown {
  const questions = headings.filter((h) => h.level === 3 && /[?？]$/.test(h.text));
  if (!questions.length) throw new GuideError(`${where}: an FAQPage guide needs ### questions ending in ?`);
  for (const q of questions) {
    if (!q.firstParagraph) throw new GuideError(`${where}: question ${JSON.stringify(q.text)} needs a paragraph answer`);
  }
  return {
    "@type": "FAQPage",
    "@id": `${url}#faq`,
    inLanguage: T[lang].htmlLang,
    mainEntity: questions.map((q) => ({
      "@type": "Question", name: plain(q.text),
      acceptedAnswer: { "@type": "Answer", text: plain(q.firstParagraph) },
    })),
  };
}

/** The contents of an article: its ## headings. */
const contentsOf = (headings: Heading[]): ContentsItem[] => headings.filter((h) => h.level === 2).map((h) => [h.id, esc(plain(h.text))]);

function toc(lang: Lang, contents: readonly ContentsItem[], open = false): string {
  const items = contents.map(contentsLine);
  return `<nav class="toc${open ? " open" : ""}" aria-labelledby="toc"><details${open ? " open" : ""}><summary class="toc-h" id="toc">${T[lang].toc}</summary><ol>\n${items.join("\n")}\n</ol></details></nav>`;
}

/** Puts `insert` before the n-th <h2 (0-based) of the body, or at its end. */
function beforeH2(html: string, n: number, insert: string): string {
  let at = -1;
  for (let i = 0; i <= n; i++) {
    at = html.indexOf("<h2 id=", at + 1);
    if (at < 0) return `${html}\n${insert}`;
  }
  return `${html.slice(0, at)}${insert}\n${html.slice(at)}`;
}

/** Puts the early app card after the intro and the first section: before the
 *  second <h2 (the first when there is one), and never above the first paragraph. */
function withEarlyCard(html: string, card: string): string {
  const h2 = [...html.matchAll(/<h2 id=/g)].map((m) => m.index!);
  const firstP = html.indexOf("<p>");
  let at = h2.length >= 2 ? h2[1] : h2.length && firstP >= 0 && firstP < h2[0] ? h2[0] : -1;
  if (at < 0) {
    if (firstP < 0) return html;
    at = html.indexOf("</p>", firstP) + "</p>".length;
  }
  return `${html.slice(0, at)}\n${card}\n${html.slice(at)}`;
}

/** A placement's campaign token: the end card keeps guides-<lang>-<slug>; the
 *  early card is gt-<lang>-<slug>, short enough for Apple's 40 for every slug. */
export function earlyToken(lang: Lang, slug: string): string {
  return `gt-${lang}-${slug}`;
}

function stepsBody(body: string, lang: Lang): string {
  return `<style>${STEPS_CSS}</style>${STEPS_FIRST}\n${cardDefs(body)}\n${body}\n<script>${stepsScript(lang)}</script>`;
}

function interactiveBody(body: string, { slug, lang }: FrontMatter): string {
  const examples = slug === "underrated-card-games" && lang === "en";
  return `<style>${INTERACTIVE_CSS}${examples ? EXAMPLE_CSS : ""}</style>\n${cardDefs(body)}\n${body}\n<script>${QUIZ_JS}${examples ? EXAMPLE_JS : ""}</script>`;
}

function authorLd(name: string): unknown {
  return name === SITE_AUTHOR
    ? { "@type": "Organization", name: SITE_NAME, url: `${SITE_ORIGIN}/` } : { "@type": "Person", name };
}

export function guidePage(guide: Guide, byKey: Map<string, Guide>): string {
  const { meta } = guide;
  const lang = meta.lang;
  const t = T[lang];
  const url = SITE_ORIGIN + guidePath(lang, meta.slug);
  const title = plain(meta.title);
  const description = plain(meta.description);
  const seoTitle = meta.seotitle === undefined ? undefined : plain(meta.seotitle);
  const graph: unknown[] = [
    {
      "@type": "Article",
      "@id": `${url}#article`,
      headline: title,
      description,
      inLanguage: t.htmlLang,
      url,
      mainEntityOfPage: url,
      image: IMAGE,
      dateModified: meta.updated,
      datePublished: meta.published,
      author: authorLd(meta.author),
      publisher: { "@type": "Organization", name: SITE_NAME, url: `${SITE_ORIGIN}/` },
      about: meta.about
        ? { "@type": "Thing", name: meta.about }
        : { "@type": "Game", name: "Sheng Ji", alternateName: lang === "hant" ? ["升級", "Tractor", "拖拉機", "八十分"] : ["升级", "Tractor", "拖拉机", "八十分"] },
      isPartOf: { "@type": "WebSite", name: SITE_NAME, url: `${SITE_ORIGIN}/` },
    },
    breadcrumbLd(lang, url, title),
  ];
  if (meta.schema === "HowTo") {
    const steps = guide.headings.filter((h) => h.level === 2 && h.firstParagraph && h.id !== "more");
    graph.push({
      "@type": "HowTo",
      "@id": `${url}#howto`,
      name: title,
      description,
      inLanguage: t.htmlLang,
      step: steps.map((h, i) => ({
        "@type": "HowToStep", position: i + 1, name: plain(h.text), text: plain(h.firstParagraph), url: `${url}#${h.id}`,
      })),
    });
  }
  if (meta.schema === "FAQPage") graph.push(faqLd(lang, url, `${lang}/${meta.slug}`, guide.headings));
  const site = { "@type": "WebSite", name: SITE_NAME, url: `${SITE_ORIGIN}/` };
  if (meta.schema === "WebApplication") {
    graph.push({
      "@type": "WebApplication", "@id": `${url}#app`, name: title, description, url, inLanguage: t.htmlLang,
      applicationCategory: "GameApplication", operatingSystem: "Any", isAccessibleForFree: true, isPartOf: site,
    });
  }
  if (meta.schema === "Dataset") {
    graph.push({
      "@type": "Dataset", "@id": `${url}#data`, name: title, description, url, inLanguage: t.htmlLang,
      dateModified: meta.updated, isAccessibleForFree: true, isPartOf: site,
      creator: { "@type": "Organization", name: SITE_NAME, url: `${SITE_ORIGIN}/` },
    });
  }
  const puzzles = [...byKey.values()].filter((g) => g.meta.lang === lang && g.meta.answer !== undefined);
  const refs = puzzles.map((g) => ({ slug: g.meta.slug, href: guidePath(lang, g.meta.slug), favoured: favouredOptions(g.meta) }));
  const puzzleAt = puzzles.indexOf(guide);
  const puzzleTools = `<style>${PUZZLE_CSS}</style>\n`;
  const copy = copyParts(guide);
  let body = copy.html;
  // a puzzle's title and lede give the answer away, so its script swaps them
  // for a neutral title until a pick (puzzle.ts); the static HTML keeps both
  const neutral = puzzleAt >= 0 ? esc(neutralTitle(meta, guide.headings)) : "";
  const titleAttrs = neutral ? ` data-pz-title="${neutral}"` : "";
  const ledeAttrs = neutral ? " data-pz-lede" : "";
  let pageCta = `${appCard(lang, `guides-${lang}-${meta.slug}`)}\n`;
  if (puzzleAt >= 0) {
    body = `${puzzleTools}${puzzleBody({
      meta, html: guide.html, headings: guide.headings, cta: pageCta.trimEnd(), hubPath: guidePath(lang, PUZZLE_HUB),
      nextPath: puzzleAt + 1 < puzzles.length ? refs[puzzleAt + 1].href : null,
    })}\n<script>${puzzleScript(lang, refs)}</script>`;
    pageCta = "";
  } else if (meta.slug === PUZZLE_HUB && refs.length) {
    body = `${puzzleTools}${puzzleHubHtml(lang, refs[0].href)}\n${guide.html}\n<script>${puzzleScript(lang, refs)}</script>`;
  }
  const stepped = hasSteps(body);
  const contents = stepped ? stepsContents(guide.headings.map((h) => ({ ...h, text: plain(h.text) }))) : contentsOf(guide.headings);
  const early = appCard(lang, earlyToken(lang, meta.slug));
  // the steps run on to the invitation to play; the card stands under it
  body = stepped ? body.replace('<h2 id="more"', `${early}\n$&`) : withEarlyCard(body, early);
  if (meta.toc) body = beforeH2(body, 0, toc(lang, contents));
  if (meta.trust) body = `${body}\n${trustBlock(lang, meta.updated)}`;
  if (hasInteractive(body)) body = interactiveBody(body, meta);
  if (stepped) body = stepsBody(numberSteps(body, contents, lang), lang);
  // a puzzle's headings give its answer away, so it lists none
  const side = puzzleAt >= 0 ? "" : sideToc(lang, contents);
  const related = meta.related.map((slug) => {
    const g = byKey.get(`${lang}/${slug}`);
    if (!g) throw new GuideError(`${lang}/${meta.slug}: related guide ${slug} does not exist`);
    return row(guidePath(lang, slug), shortTitle(g.meta));
  });
  return `${head({
    lang, title: seoTitle ?? title, description, url, alternates: alternateLinks(meta.langs, meta.slug),
    ogTitle: seoTitle ?? title, ogType: "article", ld: { "@context": "https://schema.org", "@graph": graph },
    css: codeCss(guide.html) + copy.css,
  })}
<body class="site">
${frameTop(lang, false)}
<main class="site-col${side ? " wide read" : ""}">
${side}
<article class="prose">
<h1 class="large-title long"${titleAttrs}>${esc(title).replaceAll("Sheng Ji", "Sheng&nbsp;Ji")}</h1>
<p class="lead"${ledeAttrs}>${esc(plain(meta.lead ?? meta.description))}</p>
<p class="byline">${t.by}${esc(meta.author)}${t.sep}${t.updated} ${meta.updated}</p>
${copy.button}${meta.slug === CALCULATOR_SLUG ? `${calculatorHtml(lang)}\n` : ""}${body}
</article>
<h2 class="grp-head">${t.related}</h2>
<ul class="grp">
${related.join("\n")}
${row(RULES_PATHS[lang], t.rulesText)}
${row("/ladder", t.ladderText)}
</ul>
${pageCta}${frameFoot(lang, meta.langs, meta.slug)}
</main>
${copy.script}${tocScript(side)}</body>
</html>
`;
}

/** Rows on each hub for pages that are no guide: the tech report, then the RL Game Bench paper and its runs.
 * The report is in English and Simplified Chinese and the other two are in English, so a row in another language says so. */
const REPORT_ROWS: Record<Lang, { href: string; label: string; dim: string }[]> = {
  en: [{ href: "/report", label: "How we built our own bot",
    dim: "The tech report: the model, the search, the training and the results, with charts." },
    { href: "/bench", label: "AI agents build game bots in two hours",
      dim: "The RL Game Bench paper: six agents, four games, and how strong their bots got." },
    { href: "/bench-results", label: "Watch the agents work",
      dim: "Every run in RL Game Bench, with a timeline and the full log." }],
  zh: [{ href: "/zh/report", label: "我们的机器人是怎么做出来的",
    dim: "技术报告：模型、搜索、训练和成绩，有图表，也能一步步回放牌局。" },
    { href: "/bench", label: "让 AI 用两小时写出游戏机器人（英文）",
      dim: "RL Game Bench 论文：六个 AI、四种游戏，看它们写的机器人有多强。" },
    { href: "/bench-results", label: "看 AI 是怎么做的（英文）",
      dim: "RL Game Bench 的每一次运行：时间线和完整日志。" }],
  hant: [{ href: "/zh/report", label: "我們的機器人是怎麼做出來的（簡體）",
    dim: "技術報告：模型、搜尋、訓練和成績，有圖表，也能一步步回放牌局。" },
    { href: "/bench", label: "讓 AI 用兩小時寫出遊戲機器人（英文）",
      dim: "RL Game Bench 論文：六個 AI、四種遊戲，看它們寫的機器人有多強。" },
    { href: "/bench-results", label: "看 AI 是怎麼做的（英文）",
      dim: "RL Game Bench 的每一次執行：時間軸和完整紀錄。" }],
};

export function hubPage(lang: Lang, guides: Guide[]): string {
  const t = T[lang];
  const url = SITE_ORIGIN + guidePath(lang);
  const entries = guides.map(({ meta }) => ({
    section: meta.section, href: guidePath(lang, meta.slug), name: plain(meta.title), label: shortTitle(meta), dim: plain(meta.description),
  }));
  // pages of their own, listed under how to build a bot
  entries.splice(entries.findLastIndex((e) => e.section === "bots") + 1, 0,
    ...REPORT_ROWS[lang].map((r): (typeof entries)[number] => ({ section: "bots", name: r.label, ...r })));
  const graph = [
    {
      "@type": "CollectionPage",
      "@id": `${url}#page`,
      name: t.hubH1,
      description: t.hubDescription,
      inLanguage: t.htmlLang,
      url,
      isPartOf: { "@type": "WebSite", name: SITE_NAME, url: `${SITE_ORIGIN}/` },
      mainEntity: {
        "@type": "ItemList",
        itemListElement: entries.map((e, i) => ({ "@type": "ListItem", position: i + 1, name: e.name, url: SITE_ORIGIN + e.href })),
      },
    },
    breadcrumbLd(lang, url),
  ];
  const groups = SECTIONS.map((s) => [s, entries.filter((e) => e.section === s)] as const).filter(([, es]) => es.length)
    .map(([s, es]) => `<h2 class="grp-head">${t.sections[s]}</h2>
<ul class="grp">
${es.map((e) => row(e.href, e.label, e.dim)).join("\n")}
</ul>`);
  return `${head({
    lang, title: t.hubTitle, description: t.hubDescription, url,
    alternates: alternateLinks(LANGS),
    ogTitle: t.hubH1, ogType: "website", ld: { "@context": "https://schema.org", "@graph": graph },
  })}
<body class="site">
${frameTop(lang, true)}
<main class="site-col wide hub">
<h1 class="large-title">${t.hubH1}</h1>
<p class="lead">${esc(t.hubSub)}</p>
${groups.join("\n")}
${appCard(lang, `guides-${lang}-hub`)}
${frameFoot(lang, LANGS)}
</main>
</body>
</html>
`;
}

// The rules' contents list stands open in two columns on a phone, so any rule is one tap from the top.
const RULES_CSS = `
  .toc.open ol { padding: 0 0 12px; list-style: none; columns: 2; }
  .toc.open li { margin: 0; }
  .toc.open a { display: block; padding: 5px 0; }
`;
/** The rules sections that answer an argument mid-game come first; the app card waits below them. */
const RULES_QUICK_SECTIONS = 4;

/** The rules in one language, from web/content/rules/<dir>.md. */
function rulesPage(lang: Lang, src: Source): string {
  const { meta, body } = parseFrontMatter(src.text, src.path, { slug: "rules", order: "0", related: "", section: "learn", author: SITE_NAME });
  if (meta.lang !== lang) throw new GuideError(`${src.path}: lang must match the path`);
  resetIds();
  const { html, headings } = render(body, lang);
  const t = T[lang];
  const url = SITE_ORIGIN + RULES_PATHS[lang];
  const title = plain(meta.title);
  const description = plain(meta.description);
  const org = { "@type": "Organization", name: SITE_NAME, url: `${SITE_ORIGIN}/` };
  const graph = [
    {
      "@type": "Article",
      "@id": `${url}#article`,
      headline: title,
      description,
      inLanguage: t.htmlLang,
      url,
      image: IMAGE,
      dateModified: meta.updated,
      datePublished: meta.published,
      about: { "@type": "Game", name: "Sheng Ji", alternateName: lang === "hant" ? ["升級", "Tractor", "拖拉機", "雙升", "八十分", "80 Points"] : ["升级", "Tractor", "拖拉机", "双升", "八十分", "80 Points"] },
      isPartOf: { "@type": "WebSite", name: SITE_NAME, url: `${SITE_ORIGIN}/` },
      author: org,
      publisher: org,
    },
    faqLd(lang, url, src.path, headings),
  ];
  const side = sideToc(lang, contentsOf(headings));
  const withCard = beforeH2(html, RULES_QUICK_SECTIONS, appCard(lang, `rules-${lang}-top`));
  return `${head({
    lang, title: plain(meta.seotitle ?? meta.title), description, url, alternates: alternatesOf(LANGS, (l) => RULES_PATHS[l]),
    ogTitle: title, ogType: "article", ld: { "@context": "https://schema.org", "@graph": graph }, banner: false, css: RULES_CSS,
  })}
<body class="site">
${siteHeader(lang, "rules", true)}
<main class="site-col wide read">
${side}
<article class="prose">
<h1 class="large-title">${esc(title).replaceAll("Sheng Ji", "Sheng&nbsp;Ji")}</h1>
${beforeH2(withCard, 0, toc(lang, contentsOf(headings), true))}
</article>
${appCard(lang, `rules-${lang}`)}
${siteFooter(lang, "rules", LANGS.map((l) => [l, RULES_PATHS[l]] as const))}
</main>
${tocScript(side)}</body>
</html>
`;
}

export function parseGuides(sources: Source[]): Guide[] {
  const guides: Guide[] = [];
  for (const src of sources) {
    const m = /^(en|zh|zh-hant)\/([a-z0-9-]+)\.md$/.exec(src.path);
    if (!m) throw new GuideError(`${src.path}: guides live at <en|zh|zh-hant>/<slug>.md`);
    const { meta, body } = parseFrontMatter(src.text, src.path);
    if (CONTENT_DIRS[meta.lang] !== m[1] || meta.slug !== m[2]) throw new GuideError(`${src.path}: lang and slug must match the path`);
    resetIds();
    const { html, headings } = render(body, meta.lang);
    guides.push({ meta, source: body, html, headings });
  }
  const order = (a: Guide, b: Guide) => a.meta.order - b.meta.order || a.meta.slug.localeCompare(b.meta.slug);
  guides.sort(order);
  const written = (lang: Lang) => new Set(guides.filter((g) => g.meta.lang === lang).map((g) => g.meta.slug));
  const has = Object.fromEntries(LANGS.map((l) => [l, written(l)])) as Record<Lang, Set<string>>;
  const englishOnly = new Set(guides.filter((g) => g.meta.langs.length === 1).map((g) => g.meta.slug));
  for (const slug of new Set(guides.map((g) => g.meta.slug))) {
    if (englishOnly.has(slug)) {
      const chinese = LANGS.filter((l) => l !== "en" && has[l].has(slug));
      if (chinese.length) throw new GuideError(`guide ${slug} has a ${CONTENT_DIRS[chinese[0]]} source, so it cannot say langs: en`);
      continue;
    }
    const missing = LANGS.filter((l) => !has[l].has(slug));
    if (missing.length) throw new GuideError(`guide ${slug} needs an en, a zh and a zh-hant source, or langs: en; it lacks ${missing.map((l) => CONTENT_DIRS[l]).join(", ")}`);
  }
  return guides;
}

const SITEMAP_START = "  <!-- guides: generated by scripts/build_guides.ts -->";
const SITEMAP_END = "  <!-- /guides -->";

function sitemapEntries(guides: Guide[]): string {
  const slugs = [...new Set(guides.map((g) => g.meta.slug))];
  const updated = new Map(guides.map((g) => [`${g.meta.lang}/${g.meta.slug}`, g.meta.updated]));
  const written = (slug?: string): readonly Lang[] => (slug ? guides.find((g) => g.meta.slug === slug)!.meta.langs : LANGS);
  const entry = (lang: Lang, slug?: string) => {
    const alt = alternateLinks(written(slug), slug)
      .map(([hreflang, href]) => `    <xhtml:link rel="alternate" hreflang="${hreflang}" href="${href}" />`).join("\n");
    const lastmod = slug ? `\n    <lastmod>${updated.get(`${lang}/${slug}`)}</lastmod>` : "";
    return `  <url>\n    <loc>${SITE_ORIGIN}${guidePath(lang, slug)}</loc>${lastmod}\n${alt}\n  </url>`;
  };
  const out: string[] = [];
  for (const lang of LANGS) {
    out.push(entry(lang));
    for (const slug of slugs) if (written(slug).includes(lang)) out.push(entry(lang, slug));
  }
  return out.join("\n");
}

/** The sitemap with its guides section replaced (or added before </urlset>). */
export function withGuidesInSitemap(sitemap: string, guides: Guide[]): string {
  const block = `${SITEMAP_START}\n${sitemapEntries(guides)}\n${SITEMAP_END}`;
  const start = sitemap.indexOf(SITEMAP_START);
  const end = sitemap.indexOf(SITEMAP_END);
  if (start >= 0 && end > start) return sitemap.slice(0, start) + block + sitemap.slice(end + SITEMAP_END.length);
  const close = sitemap.lastIndexOf("</urlset>");
  if (close < 0) throw new GuideError("sitemap.xml has no </urlset>");
  return `${sitemap.slice(0, close)}${block}\n${sitemap.slice(close)}`;
}

const LLMS_START = "<!-- guides: generated by scripts/build_guides.ts -->";
const LLMS_END = "<!-- /guides -->";

/** llms.txt with its guides section replaced: each guide in each language, one line apiece. */
export function withGuidesInLlms(llms: string, guides: Guide[]): string {
  const heading = { en: "## Guides (English)", zh: "## 攻略（简体中文）", hant: "## 攻略（繁體中文）" };
  const lines = [LLMS_START];
  for (const lang of LANGS) {
    lines.push("", heading[lang], "");
    for (const g of guides.filter((x) => x.meta.lang === lang)) {
      lines.push(`- [${plain(g.meta.title)}](${SITE_ORIGIN}${guidePath(lang, g.meta.slug)}): ${plain(g.meta.description)}`);
    }
  }
  lines.push("", LLMS_END);
  const start = llms.indexOf(LLMS_START);
  const end = llms.indexOf(LLMS_END);
  if (start < 0 || end < start) throw new GuideError("llms.txt has no guides section markers");
  return llms.slice(0, start) + lines.join("\n") + llms.slice(end + LLMS_END.length);
}

/** Every generated file under web/public/, keyed by its path there; given the
 *  rules' sources (`rules`, one <dir>.md per language), the rules pages too. */
export function buildSite(sources: Source[], sitemap: string, llms: string, rules?: Source[]): Map<string, string> {
  const guides = parseGuides(sources);
  const byKey = new Map(guides.map((g) => [`${g.meta.lang}/${g.meta.slug}`, g]));
  const out = new Map<string, string>();
  for (const lang of LANGS) {
    const mine = guides.filter((g) => g.meta.lang === lang);
    out.set(outputFile(guidePath(lang)), hubPage(lang, mine));
    for (const g of mine) {
      const path = guidePath(lang, g.meta.slug);
      out.set(outputFile(path), guidePage(g, byKey));
      if (g.meta.copy) out.set(`${path.slice(1)}.md`, pageMarkdown(g.meta, g.source, path));
    }
  }
  out.set("sitemap.xml", withGuidesInSitemap(sitemap, guides));
  out.set("llms.txt", withGuidesInLlms(llms, guides));
  if (rules) {
    for (const lang of LANGS) {
      const src = rules.find((r) => r.path === `${CONTENT_DIRS[lang]}.md`);
      if (!src) throw new GuideError(`the rules lack ${CONTENT_DIRS[lang]}.md`);
      out.set(outputFile(RULES_PATHS[lang]), rulesPage(lang, src));
    }
  }
  return out;
}
