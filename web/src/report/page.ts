// The tech report at /report: a finished page written elsewhere, imported as
// it is. Its source is one HTML fragment (a title, styles, the article and
// its scripts); this file puts a real document around it: the head a browser,
// a search engine and a link preview need, the site's own copies of its fonts
// and a link home. Nothing in the fragment is edited here or by hand:
// scripts/import_report.ts writes public/report/index.html, and page.test.ts
// rebuilds the committed page from its own fragment.

// @ts-expect-error jsdom ships no types and the repo has none
import { JSDOM } from "jsdom";
import { SITE_ORIGIN } from "../siteOrigin.ts";

export class ReportError extends Error {}

export const REPORT_URL = `${SITE_ORIGIN}/report`;
const TITLE = "Sheng Ji AI Tech Report";
const DESCRIPTION = "How we built a bot for Sheng Ji (升级, Tractor): a transformer, search over hidden cards and a self-play loop run by AI agents, with replays you can step through.";
const IMAGE = `${SITE_ORIGIN}/og/report.jpg`;
const IMAGE_ALT = "Sheng Ji AI, 升级: on a card table, the partner leads a pair of 8s and the bot answers with both little jokers.";
const PUBLISHED = "2026-12-22";

/** Each font file, its content's hash and its face. The hash is in the
 *  address, so a browser may keep a file for good (server.py WebFiles). */
export interface FontFile { file: string; hash: string }
const FACES: readonly { file: string; family: string; style?: "italic"; weight: string }[] = [
  { file: "schibsted-grotesk.woff2", family: "Schibsted Grotesk", weight: "500 800" },
  { file: "newsreader.woff2", family: "Newsreader", weight: "400 600" },
  { file: "newsreader-italic.woff2", family: "Newsreader", style: "italic", weight: "400" },
  { file: "plex-mono-400.woff2", family: "IBM Plex Mono", weight: "400" },
  { file: "plex-mono-500.woff2", family: "IBM Plex Mono", weight: "500" },
];
export const FONT_FILES: readonly string[] = FACES.map((f) => f.file);
/** The faces the first screen draws. */
const PRELOAD = new Set(["schibsted-grotesk.woff2", "newsreader.woff2"]);
const LATIN = "U+0000-00FF, U+0131, U+0152-0153, U+02BB-02BC, U+02C6, U+02DA, U+02DC, U+0304, U+0308, U+0329, U+2000-206F, U+20AC, U+2122, U+2191, U+2193, U+2212, U+2215, U+FEFF, U+FFFD";

const LEAD = /^<title>[^<]*<\/title>\s*(?:<meta name="claude:[^>]*>\s*)?/;
const FONT_LINK = /<link rel="stylesheet" href="https:\/\/fonts\.googleapis\.com\/[^"]*">\s*/g;
const OPEN = "<!-- the report, as built -->\n";
const CLOSE = "\n<!-- /the report -->";

/** The fragment's own part: its styles and its article, without the title,
 *  the host's meta tag and the font link the document replaces. */
export function reportContent(fragment: string): string {
  const content = fragment.replace(LEAD, "").replace(FONT_LINK, "").trim();
  if (content === fragment.trim()) throw new ReportError("the report starts with its <title>");
  return content;
}

/** The content of a built page. */
export function contentOf(page: string): string {
  const from = page.indexOf(OPEN), to = page.lastIndexOf(CLOSE);
  if (from < 0 || to < from) throw new ReportError("the page holds no report");
  return page.slice(from + OPEN.length, to);
}

const count = (content: string, re: RegExp) => content.match(re)?.length ?? 0;
const PAIRED = ["style", "script", "main", "section", "svg", "details", "figure", "table", "div", "button"];
/** Pictures and films the report shows live beside it, in public/report/media/. */
const MEDIA = /^\/report\/media\/([\w.-]+)(?:\?v=\w+)?$/;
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
export function mediaFiles(content: string): string[] {
  return loads(parse(content)).flatMap((u) => MEDIA.exec(u)?.[1] ?? []);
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

const STRUCTURED = JSON.stringify({
  "@context": "https://schema.org",
  "@type": "TechArticle",
  "@id": `${REPORT_URL}#article`,
  headline: TITLE,
  description: DESCRIPTION,
  url: REPORT_URL,
  mainEntityOfPage: REPORT_URL,
  image: IMAGE,
  inLanguage: "en",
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

/** The link home: in the page's own type and colours, at its top left corner. */
const HOME_CSS = `.site-home{position:absolute;top:max(6px,env(safe-area-inset-top,0px));left:calc(16px + env(safe-area-inset-left,0px));display:inline-flex;align-items:center;gap:6px;min-height:44px;font:700 15px var(--display);color:var(--felt);text-decoration:none}
.site-home:hover span{text-decoration:underline;text-underline-offset:3px}
@media (max-width:720px){.site-home{position:relative;left:auto;top:auto;margin-top:4px}}`;

export function reportPage(content: string, fonts: readonly FontFile[]): string {
  const bad = problems(content);
  if (bad.length) throw new ReportError(bad.join("; "));
  const src = (file: string) => {
    const font = fonts.find((f) => f.file === file);
    if (!font) throw new ReportError(`no font ${file}`);
    return `/report/fonts/${file}?v=${font.hash}`;
  };
  const [light, dark] = [...content.matchAll(/--paper:(#[0-9a-f]{6})/g)].map((m) => m[1]);
  if (!light || !dark) throw new ReportError("it names no light and dark --paper");
  const faces = FACES.map((f) => `@font-face{font-family:"${f.family}";font-style:${f.style ?? "normal"};font-weight:${f.weight};font-display:swap;src:url(${src(f.file)}) format("woff2");unicode-range:${LATIN}}`);
  return `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="color-scheme" content="light dark">
<meta name="theme-color" content="${light}" media="(prefers-color-scheme: light)">
<meta name="theme-color" content="${dark}" media="(prefers-color-scheme: dark)">
<title>${TITLE}</title>
<meta name="description" content="${DESCRIPTION}">
<link rel="icon" type="image/svg+xml" href="/favicon.svg">
<link rel="apple-touch-icon" href="/apple-touch-icon.png">
<link rel="canonical" href="${REPORT_URL}" />
<meta property="og:type" content="article">
<meta property="og:site_name" content="Sheng Ji 升级">
<meta property="og:url" content="${REPORT_URL}">
<meta property="og:title" content="${TITLE}">
<meta property="og:description" content="${DESCRIPTION}">
<meta property="og:image" content="${IMAGE}">
<meta property="og:image:type" content="image/jpeg">
<meta property="og:image:width" content="1200">
<meta property="og:image:height" content="630">
<meta property="og:image:alt" content="${IMAGE_ALT}">
<meta property="article:published_time" content="${PUBLISHED}">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="${TITLE}">
<meta name="twitter:description" content="${DESCRIPTION}">
<meta name="twitter:image" content="${IMAGE}">
<meta name="twitter:image:alt" content="${IMAGE_ALT}">
<script type="application/ld+json">
${STRUCTURED}
</script>
${FONT_FILES.filter((f) => PRELOAD.has(f)).map((f) => `<link rel="preload" as="font" type="font/woff2" href="${src(f)}" crossorigin>`).join("\n")}
<style>${faces.join("\n")}
${RESET_CSS}
${HOME_CSS}</style>
</head>
<body>
<a class="site-home" href="/"><b lang="zh-Hans">升级</b> <span>Sheng Ji</span></a>
${OPEN}${content}${CLOSE}
</body>
</html>
`;
}
