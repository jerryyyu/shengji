// The tech report at /report, and in Chinese at /zh/report: a finished page written elsewhere, imported as
// it is. Its source is one HTML fragment (a title, styles, the article and
// its scripts); this file puts a real document around it: the head a browser,
// a search engine and a link preview need, the site's own copies of its fonts
// and a link home. Nothing in the fragment is edited here or by hand:
// scripts/import_report.ts writes public/report/ and public/zh/report/, and page.test.ts
// rebuilds each committed page from its own fragment.

// @ts-expect-error jsdom ships no types and the repo has none
import { JSDOM } from "jsdom";
import { SITE_ORIGIN } from "../siteOrigin.ts";

export class ReportError extends Error {}

export type ReportLang = "en" | "zh";
export const REPORT_LANGS: readonly ReportLang[] = ["en", "zh"];

interface Edition {
  path: string; hreflang: string; locale: string; name: string; title: string; description: string; image: string; imageAlt: string;
  /** The families the page draws in; the rest of its text is in system fonts. */
  families: readonly string[]; preload: readonly string[];
}
export const EDITIONS: Record<ReportLang, Edition> = {
  en: {
    path: "/report", hreflang: "en", locale: "en_US", name: "English",
    title: "Sheng Ji AI Tech Report",
    description: "How we built a bot for Sheng Ji (升级, Tractor): a transformer, search over hidden cards and a self-play loop run by AI agents, with replays you can step through.",
    image: "/og/report.jpg",
    imageAlt: "Sheng Ji AI, 升级: on a card table, the partner leads a pair of 8s and the bot answers with both little jokers.",
    families: ["Schibsted Grotesk", "Newsreader", "IBM Plex Mono"], preload: ["schibsted-grotesk.woff2", "newsreader.woff2"],
  },
  zh: {
    path: "/zh/report", hreflang: "zh-Hans", locale: "zh_CN", name: "中文",
    title: "升级 AI 技术报告",
    description: "我们怎么做出一个打升级（拖拉机、双升）的机器人：一个 Transformer，对着看不见的牌做搜索，再由 AI 智能体推着自我对弈一圈圈转。真实牌局可以一步步回放。",
    image: "/og/report-zh.jpg",
    imageAlt: "升级 AI 技术报告：牌桌上，对家领出一对 8，机器人用两张小王毙掉。",
    families: ["Schibsted Grotesk", "IBM Plex Mono"], preload: ["schibsted-grotesk.woff2"],
  },
};
export const reportUrl = (lang: ReportLang) => `${SITE_ORIGIN}${EDITIONS[lang].path}`;
const PUBLISHED = "2026-12-22";

/** Each font file, its content's hash and its face. The hash is in the
 *  address, so a browser may keep a file for good (server.py WebFiles). */
export interface HashedFile { file: string; hash: string }
const FACES: readonly { file: string; family: string; style?: "italic"; weight: string }[] = [
  { file: "schibsted-grotesk.woff2", family: "Schibsted Grotesk", weight: "500 800" },
  { file: "newsreader.woff2", family: "Newsreader", weight: "400 600" },
  { file: "newsreader-italic.woff2", family: "Newsreader", style: "italic", weight: "400" },
  { file: "plex-mono-400.woff2", family: "IBM Plex Mono", weight: "400" },
  { file: "plex-mono-500.woff2", family: "IBM Plex Mono", weight: "500" },
];
export const FONT_FILES: readonly string[] = FACES.map((f) => f.file);
const LATIN = "U+0000-00FF, U+0131, U+0152-0153, U+02BB-02BC, U+02C6, U+02DA, U+02DC, U+0304, U+0308, U+0329, U+2000-206F, U+20AC, U+2122, U+2191, U+2193, U+2212, U+2215, U+FEFF, U+FFFD";

const LEAD = /^<title>[^<]*<\/title>\s*(?:<meta name="claude:[^>]*>\s*)?/;
const FONT_LINK = /<link rel="stylesheet" href="https:\/\/fonts\.googleapis\.com\/[^"]*">\s*/g;
const OPEN = "<!-- the report, as built -->\n";
const CLOSE = "\n<!-- /the report -->";

/** A film or picture as the fragment names it: beside the page, wherever that
 *  is. */
const BESIDE = /(\s(?:src|poster)=")report\/media\/([\w.-]+)"/g;

/** The fragment's own part: its styles and its article, without the title,
 *  the host's meta tag and the font link the document replaces. Its films and
 *  pictures get this site's address for them, with their hash. */
export function reportContent(fragment: string, media: readonly HashedFile[] = []): string {
  const content = fragment.replace(LEAD, "").replace(FONT_LINK, "").trim();
  if (content === fragment.trim()) throw new ReportError("the report starts with its <title>");
  return content.replace(BESIDE, (_, attribute: string, file: string) => {
    const found = media.find((m) => m.file === file);
    if (!found) throw new ReportError(`put this in public/report/media/ first: ${file}`);
    return `${attribute}/report/media/${file}?v=${found.hash}"`;
  });
}

/** The content of a built page. */
export function contentOf(page: string): string {
  const from = page.indexOf(OPEN), to = page.lastIndexOf(CLOSE);
  if (from < 0 || to < from) throw new ReportError("the page holds no report");
  return page.slice(from + OPEN.length, to);
}

const count = (content: string, re: RegExp) => content.match(re)?.length ?? 0;
const PAIRED = ["style", "script", "main", "section", "svg", "details", "figure", "table", "div", "button", "video"];
/** Pictures and films the report shows live beside it, in public/report/media/. */
const MEDIA = /^\/report\/media\/([\w.-]+)\?v=(\w+)$/;
const CSS_LOADED = /@import\s*([^;]*)|url\(\s*["']?([^)"']*)["']?\s*\)|image-set\(\s*["']([^"']*)/g;
/** Elements that would move the page's addresses or hold a page of their own. */
const FOREIGN = "base,meta,iframe,frame,object,embed,portal";

/** The content as a browser reads it, in a document that runs and fetches nothing. */
const parse = (content: string): ParentNode => JSDOM.fragment(content);

const cssLoads = (css: string): string[] => [...css.matchAll(CSS_LOADED)].map((m) => m[1] ?? m[2] ?? m[3]);

function attributeLoads(el: Element, { localName: name, value }: Attr): string[] {
  if (name === "srcset" || name === "imagesrcset") return value.split(/,\s+|,(?=https?:|\/)/).map((c) => c.trim().split(/\s+/)[0]);
  if (name === "src" || name === "poster" || name === "background") return [value.trim()];
  if (name === "href" && !el.matches("a, area")) return [value.trim()];
  return cssLoads(value);
}

/** Every address the content makes a browser fetch by itself. */
function loads(root: ParentNode): string[] {
  const attributes = [...root.querySelectorAll("*")].flatMap((el) => [...el.attributes].flatMap((a) => attributeLoads(el, a)));
  const styles = [...root.querySelectorAll("style")].flatMap((el) => cssLoads(el.textContent));
  return [...attributes, ...styles].filter((u) => !u.startsWith("#") && !u.startsWith("data:"));
}

/** The files in public/report/media/ the content shows. */
export function mediaFiles(content: string): HashedFile[] {
  return loads(parse(content)).flatMap((u) => { const m = MEDIA.exec(u); return m ? [{ file: m[1], hash: m[2] }] : []; });
}

function unclosed(content: string): string[] {
  return PAIRED.map((tag) => ({ tag, opened: count(content, new RegExp(`<${tag}[\\s>]`, "g")), closed: count(content, new RegExp(`</${tag}>`, "g")) }))
    .filter((t) => t.opened !== t.closed).map((t) => `${t.opened} <${t.tag}> but ${t.closed} </${t.tag}>`);
}

function deadLinks(root: ParentNode): string[] {
  const ids = new Set([...root.querySelectorAll("[id]")].map((el) => el.id));
  return [...root.querySelectorAll("a[href], area[href]")].flatMap((el) => el.getAttribute("href")?.trim() ?? [])
    .filter((href) => href.length > 1 && href.startsWith("#") && !ids.has(decodeURIComponent(href.slice(1)))).map((href) => `it links ${href}, which it doesn't have`);
}

/** Why `content` can't be published as it is; empty when it can. */
export function problems(content: string): string[] {
  const root = parse(content);
  const h1s = root.querySelectorAll("h1").length;
  const whole = content.startsWith("<style>") && content.endsWith("</script>") && content.includes('<main class="v2">');
  return [
    ...(h1s === 1 ? [] : [`${h1s} h1 headings, not one`]),
    ...(/<!doctype|<html[\s>]|<head[\s>]|<body[\s>]/i.test(content) ? ["it already has a document around it"] : []),
    ...(whole ? [] : ["it is cut short: styles, a main and scripts were expected"]),
    ...(content.includes(OPEN.trim()) || content.includes(CLOSE.trim()) ? ["it holds this page's own marks"] : []),
    ...unclosed(content),
    ...[...root.querySelectorAll(FOREIGN)].map((el) => `it holds a <${el.localName}>`),
    ...loads(root).filter((u) => !MEDIA.test(u)).map((u) => `it loads ${u.slice(0, 90)}`),
    ...deadLinks(root),
  ];
}

const structured = (lang: ReportLang) => JSON.stringify({
  "@context": "https://schema.org",
  "@type": "TechArticle",
  "@id": `${reportUrl(lang)}#article`,
  headline: EDITIONS[lang].title,
  description: EDITIONS[lang].description,
  url: reportUrl(lang),
  mainEntityOfPage: reportUrl(lang),
  image: SITE_ORIGIN + EDITIONS[lang].image,
  inLanguage: EDITIONS[lang].hreflang,
  ...(lang === "en" ? {} : { translationOfWork: { "@id": `${reportUrl("en")}#article` } }),
  datePublished: PUBLISHED,
  author: [{ "@type": "Person", name: "Jerry Yu" }, { "@type": "SoftwareApplication", name: "Claude" }, { "@type": "SoftwareApplication", name: "Codex" }],
  publisher: { "@type": "Organization", name: "Sheng Ji 升级", url: `${SITE_ORIGIN}/` },
  about: { "@type": "Game", name: "Sheng Ji", alternateName: ["升级", "Tractor", "拖拉机"] },
}, null, 1);

/** What the report counts on from the page it was written in: `hidden` hides
 *  whatever display a class gives, pictures fit, and the notch and home bar
 *  stay clear. It comes first, so the report's own rules win. */
const RESET_CSS = `[hidden]:not([hidden=until-found i]){display:none!important}
img{max-width:100%}
html{scroll-padding-top:env(safe-area-inset-top,0px);padding:env(safe-area-inset-top,0px) env(safe-area-inset-right,0px) env(safe-area-inset-bottom,0px) env(safe-area-inset-left,0px)}`;

/** The link home and the other language: in the page's own type and colours,
 *  along its top left. */
const BAR_CSS = `.site-bar{position:absolute;top:max(6px,env(safe-area-inset-top,0px));left:calc(16px + env(safe-area-inset-left,0px));display:flex;align-items:center;gap:18px;font:700 15px var(--display)}
.site-bar a,.site-bar span[aria-current]{display:inline-flex;align-items:center;gap:6px;min-height:44px;color:var(--felt);text-decoration:none}
.site-bar a:hover span{text-decoration:underline;text-underline-offset:3px}
.site-bar .langs{display:flex;gap:12px;font-weight:500;font-size:14px}
.site-bar span[aria-current]{color:var(--muted)}
@media (max-width:720px){.site-bar{position:relative;left:auto;top:auto;margin-top:4px;justify-content:space-between}}`;

function siteBar(lang: ReportLang): string {
  const langs = REPORT_LANGS.map((l) => (l === lang
    ? `<span aria-current="page">${EDITIONS[l].name}</span>`
    : `<a href="${EDITIONS[l].path}" hreflang="${EDITIONS[l].hreflang}" lang="${EDITIONS[l].hreflang}"><span>${EDITIONS[l].name}</span></a>`));
  return `<nav class="site-bar"><a href="/"><b lang="zh-Hans">升级</b> <span>Sheng Ji</span></a><span class="langs">${langs.join("")}</span></nav>`;
}

/** `media` is what public/report/media/ holds: every film and picture the
 *  content shows must be there, with that hash. */
export function reportPage(lang: ReportLang, content: string, fonts: readonly HashedFile[], media: readonly HashedFile[]): string {
  const edition = EDITIONS[lang], url = reportUrl(lang), image = SITE_ORIGIN + edition.image;
  const absent = mediaFiles(content).filter((shown) => !media.some((m) => m.file === shown.file && m.hash === shown.hash));
  const bad = [...problems(content), ...absent.map((m) => `public/report/media/ has no ${m.file} with hash ${m.hash}`)];
  if (bad.length) throw new ReportError(bad.join("; "));
  const src = (file: string) => {
    const font = fonts.find((f) => f.file === file);
    if (!font) throw new ReportError(`no font ${file}`);
    return `/report/fonts/${file}?v=${font.hash}`;
  };
  const [light, dark] = [...content.matchAll(/--paper:(#[0-9a-f]{6})/g)].map((m) => m[1]);
  if (!light || !dark) throw new ReportError("it names no light and dark --paper");
  const faces = FACES.filter((f) => edition.families.includes(f.family)).map((f) => `@font-face{font-family:"${f.family}";font-style:${f.style ?? "normal"};font-weight:${f.weight};font-display:swap;src:url(${src(f.file)}) format("woff2");unicode-range:${LATIN}}`);
  return `<!doctype html>
<html lang="${edition.hreflang}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="color-scheme" content="light dark">
<meta name="theme-color" content="${light}" media="(prefers-color-scheme: light)">
<meta name="theme-color" content="${dark}" media="(prefers-color-scheme: dark)">
<title>${edition.title}</title>
<meta name="description" content="${edition.description}">
<link rel="icon" type="image/svg+xml" href="/favicon.svg">
<link rel="apple-touch-icon" href="/apple-touch-icon.png">
<link rel="canonical" href="${url}" />
${[...REPORT_LANGS.map((l) => [EDITIONS[l].hreflang, l] as const), ["x-default", "en"] as const].map(([code, l]) => `<link rel="alternate" hreflang="${code}" href="${reportUrl(l)}" />`).join("\n")}
<meta property="og:type" content="article">
<meta property="og:locale" content="${edition.locale}">
<meta property="og:site_name" content="Sheng Ji 升级">
<meta property="og:url" content="${url}">
<meta property="og:title" content="${edition.title}">
<meta property="og:description" content="${edition.description}">
<meta property="og:image" content="${image}">
<meta property="og:image:type" content="image/jpeg">
<meta property="og:image:width" content="1200">
<meta property="og:image:height" content="630">
<meta property="og:image:alt" content="${edition.imageAlt}">
<meta property="article:published_time" content="${PUBLISHED}">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="${edition.title}">
<meta name="twitter:description" content="${edition.description}">
<meta name="twitter:image" content="${image}">
<meta name="twitter:image:alt" content="${edition.imageAlt}">
<script type="application/ld+json">
${structured(lang)}
</script>
${edition.preload.map((f) => `<link rel="preload" as="font" type="font/woff2" href="${src(f)}" crossorigin>`).join("\n")}
<style>${faces.join("\n")}
${RESET_CSS}
${BAR_CSS}</style>
</head>
<body>
${siteBar(lang)}
${OPEN}${content}${CLOSE}
</body>
</html>
`;
}
