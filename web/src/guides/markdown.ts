// The small Markdown subset the guides are written in, converted to HTML.
// Every character of source text is escaped before any markup is added, so a
// guide can hold no raw HTML; links may only point at a site path or https.
//
// Blocks: # to ### headings, paragraphs, - and 1. lists, pipe tables,
// > notes, ```cards fences (cards.ts; the quiz kind is interactive.ts, the step
// and fullhand kinds howto.ts), and ```python, ```sh and ```json fences shown as written. Inline: **bold**, *italic*,
// `code`, [text](href). A heading may end in {#id} to fix its anchor. A red suit sign with its rank (♥K, ♦10) is coloured.

import { esc, parseBlock, renderBlock, type Lang } from "./cards.ts";
import { renderQuiz } from "./interactive.ts";
import { renderFullHand, renderStep, stepText } from "./howto.ts";

export interface FrontMatter {
  title: string;
  /** The whole <title> and the share title, written to the search phrasing; without it the page's is the title. The H1 stays the title. */
  seotitle?: string;
  description: string;
  /** The line under the title, when it is not the description. */
  lead?: string;
  slug: string;
  order: number;
  related: string[];
  updated: string;
  /** The first-publish date (YYYY-MM-DD): the Article's datePublished; `updated` is its dateModified. */
  published: string;
  /** The byline's name, also the Article's author in the page's JSON-LD. */
  author: string;
  lang: Lang;
  schema?: string;
  /** The languages the guide is written in: all three unless `langs: en` says only English. */
  langs: Lang[];
  /** What the page is about when that is not Sheng Ji, e.g. "Trick-taking card games". */
  about?: string;
  /** `trust: yes` ends the article with who wrote it, how it is checked and where to report a mistake. */
  trust?: boolean;
  /** `toc: yes` puts a table of contents of the ## headings before the first one. */
  toc?: boolean;
  /** `copy: yes` gives the page and its code Copy buttons, and a Markdown file beside it (copyPage.ts). */
  copy?: boolean;
  /** A puzzle's favoured option letters, e.g. "A" or "B C D" (puzzle.ts). */
  answer?: string;
  /** The hub section the guide is listed under (SECTIONS). */
  section: Section;
  /** The guide's row title on the hub and in related lists; without it, the title. */
  short?: string;
}

/** The hub's sections, in their order on the page. */
export const SECTIONS = ["learn", "better", "tough", "bots", "games"] as const;
export type Section = (typeof SECTIONS)[number];

export class GuideError extends Error {}

const REQUIRED = ["title", "description", "slug", "order", "related", "updated", "published", "author", "lang", "section"] as const;

/** The front matter and the body; `defaults` stands in for keys a page of its kind leaves out. */
export function parseFrontMatter(src: string, where: string, defaults: Readonly<Record<string, string>> = {}): { meta: FrontMatter; body: string } {
  const m = /^---\n([\s\S]*?)\n---\n/.exec(src);
  if (!m) throw new GuideError(`${where}: no front matter`);
  const raw: Record<string, string> = { ...defaults };
  for (const line of m[1].split("\n")) {
    if (!line.trim()) continue;
    const kv = /^([a-z]+):\s*(.*)$/.exec(line);
    if (!kv) throw new GuideError(`${where}: bad front matter line ${JSON.stringify(line)}`);
    raw[kv[1]] = kv[2].trim().replace(/^"(.*)"$/, "$1");
  }
  for (const key of REQUIRED) {
    if (!(key in raw)) throw new GuideError(`${where}: front matter lacks ${key}`);
  }
  const related = raw.related.replace(/^\[|\]$/g, "").split(",").map((s) => s.trim()).filter(Boolean);
  const order = Number(raw.order);
  if (!Number.isInteger(order)) throw new GuideError(`${where}: order must be an integer`);
  if (!/^[a-z0-9]+(-[a-z0-9]+)*$/.test(raw.slug)) throw new GuideError(`${where}: bad slug`);
  if (!/^\d{4}-\d{2}-\d{2}$/.test(raw.updated)) throw new GuideError(`${where}: updated must be YYYY-MM-DD`);
  if (!/^\d{4}-\d{2}-\d{2}$/.test(raw.published)) throw new GuideError(`${where}: published must be YYYY-MM-DD`);
  if (raw.published > raw.updated) throw new GuideError(`${where}: published is after updated`);
  if (raw.lang !== "en" && raw.lang !== "zh" && raw.lang !== "hant") throw new GuideError(`${where}: lang must be en, zh or hant`);
  if (raw.toc !== undefined && raw.toc !== "yes") throw new GuideError(`${where}: toc may only be yes`);
  if (raw.langs !== undefined && raw.langs !== "en") throw new GuideError(`${where}: langs may only be en`);
  if (raw.langs === "en" && raw.lang !== "en") throw new GuideError(`${where}: an English-only guide has lang en`);
  const section = SECTIONS.find((s) => s === raw.section);
  if (!section) throw new GuideError(`${where}: section must be one of ${SECTIONS.join(", ")}`);
  const langs: Lang[] = raw.langs === "en" ? ["en"] : ["en", "zh", "hant"];
  return {
    meta: {
      title: raw.title, seotitle: raw.seotitle, description: raw.description, lead: raw.lead, slug: raw.slug, order, related,
      updated: raw.updated, published: raw.published, author: raw.author, lang: raw.lang as Lang, schema: raw.schema, answer: raw.answer,
      langs, about: raw.about, toc: raw.toc === "yes", trust: raw.trust === "yes", copy: raw.copy === "yes", section, short: raw.short,
    },
    body: src.slice(m[0].length),
  };
}

function safeHref(href: string): string | null {
  if (/^\/(?!\/)[^\s"<>]*$/.test(href) || /^https:\/\/[^\s"<>]+$/.test(href) || /^#[\w-]+$/.test(href)) return href;
  return null;
}

/** Inline formatting over already-plain text. */
export function inline(text: string): string {
  const out: string[] = [];
  // code spans and links first, so their contents are not re-formatted
  const re = /`([^`]+)`|\[([^\]]+)\]\(([^)\s]+)\)/g;
  let last = 0;
  for (let m = re.exec(text); m; m = re.exec(text)) {
    out.push(emphasis(text.slice(last, m.index)));
    if (m[1] !== undefined) {
      out.push(`<code>${esc(m[1])}</code>`);
    } else {
      const href = safeHref(m[3]);
      out.push(href ? `<a href="${esc(href)}">${emphasis(m[2])}</a>` : emphasis(m[2]));
    }
    last = m.index + m[0].length;
  }
  out.push(emphasis(text.slice(last)));
  return out.join("");
}

function emphasis(text: string): string {
  return esc(text)
    .replace(/\*\*(\S(?:[^*]*?\S)?)\*\*/g, "<strong>$1</strong>")
    .replace(/(^|[^*\w])\*(\S(?:[^*]*?\S)?)\*(?![*\w])/g, "$1<em>$2</em>")
    .replace(/([♥♦](?:10|[2-9JQKA])?)/g, '<span class="red">$1</span>');
}

function slugId(text: string, used: Set<string>): string {
  let id = text.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") || "s";
  if (/^s$/.test(id) || used.has(id)) {
    let n = used.size + 1;
    while (used.has(`s${n}`)) n += 1;
    id = id === "s" ? `s${n}` : `${id}-${n}`;
  }
  used.add(id);
  return id;
}

/** An id the heading names itself, which no other heading may have taken. */
function fixedId(id: string, used: Set<string>): string {
  if (used.has(id)) throw new GuideError(`two headings share the id ${id}`);
  used.add(id);
  return id;
}

const CODE_FENCES: ReadonlySet<string> = new Set(["python", "sh", "json"]);

export interface Heading {
  level: number;
  text: string;
  id: string;
  firstParagraph: string;
}

export interface Rendered {
  html: string;
  headings: Heading[];
}

function tableHtml(rows: string[]): string {
  const cells = (row: string) => row.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
  const head = cells(rows[0]);
  const align = cells(rows[1]).map((c) => (/^:-+:$/.test(c) ? "center" : /^-+:$/.test(c) ? "right" : ""));
  const th = head.map((c, i) => `<th${align[i] ? ` style="text-align:${align[i]}"` : ""}>${inline(c)}</th>`).join("");
  const body = rows.slice(2).map((r) => "<tr>" + cells(r).map((c, i) =>
    `<td${align[i] ? ` style="text-align:${align[i]}"` : ""}>${inline(c)}</td>`).join("") + "</tr>").join("\n");
  return `<div class="table"><table>\n<thead><tr>${th}</tr></thead>\n<tbody>\n${body}\n</tbody>\n</table></div>`;
}

/** The figures with a renderer of their own; cards.ts draws every other kind. */
const FIGURES: ReadonlyMap<string, typeof renderQuiz> = new Map([
  ["quiz", renderQuiz], ["step", renderStep], ["fullhand", (_, lang) => renderFullHand(lang)],
]);

/** A fence's HTML: a figure for ```cards, the text itself for code. */
function fenceHtml(kind: string, src: string, lang: Lang): string {
  if (CODE_FENCES.has(kind)) return `<pre class="code"><code>${esc(src)}</code></pre>`;
  if (kind !== "cards") throw new GuideError(`unknown fence ${JSON.stringify(kind)}`);
  const { kind: figure, fields } = parseBlock(src);
  const draw = FIGURES.get(figure);
  return draw ? draw(fields, lang, inline) : renderBlock(src, lang, inline);
}

/** A step's section is described by what its table says. */
function nameStep(heading: Heading | undefined, kind: string, src: string, lang: Lang): void {
  if (!heading || heading.firstParagraph || kind !== "cards") return;
  const { kind: figure, fields } = parseBlock(src);
  if (figure === "step") heading.firstParagraph = stepText(fields, lang);
}

/** Markdown body to HTML. The page's h1 comes from the front matter, so a
 *  `#` heading in the body is refused. */
export function render(body: string, lang: Lang): Rendered {
  const lines = body.replace(/\r\n?/g, "\n").split("\n");
  const html: string[] = [];
  const headings: Heading[] = [];
  const used = new Set<string>();
  let i = 0;
  const isBlank = (l: string | undefined) => l === undefined || !l.trim();
  const startsBlock = (l: string) => /^(#{1,6}\s|```|[-*]\s|\d+\.\s|>\s?|\|)/.test(l);
  while (i < lines.length) {
    const line = lines[i];
    if (isBlank(line)) { i += 1; continue; }
    const h = /^(#{1,6})\s+(.*?)(?:\s+\{#([a-z][a-z0-9-]*)\})?$/.exec(line);
    if (h) {
      const level = h[1].length;
      if (level === 1 || level > 3) throw new GuideError(`only ## and ### headings: ${JSON.stringify(line)}`);
      const id = h[3] ? fixedId(h[3], used) : slugId(h[2], used);
      headings.push({ level, text: h[2], id, firstParagraph: "" });
      html.push(`<h${level} id="${id}">${inline(h[2])}</h${level}>`);
      i += 1;
      continue;
    }
    if (line.startsWith("```")) {
      const kind = line.slice(3).trim();
      const start = i + 1;
      let end = start;
      while (end < lines.length && !lines[end].startsWith("```")) end += 1;
      if (end >= lines.length) throw new GuideError("unclosed fence");
      const src = lines.slice(start, end).join("\n");
      html.push(fenceHtml(kind, src, lang));
      nameStep(headings.at(-1), kind, src, lang);
      i = end + 1;
      continue;
    }
    if (line.startsWith("|")) {
      const rows: string[] = [];
      while (i < lines.length && lines[i].startsWith("|")) rows.push(lines[i++]);
      if (rows.length < 2 || !/^\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?$/.test(rows[1].trim())) {
        throw new GuideError("a table needs a header row and a --- row");
      }
      html.push(tableHtml(rows));
      continue;
    }
    const list = /^([-*]|\d+\.)\s+/.exec(line);
    if (list) {
      const ordered = /\d/.test(list[1]);
      const items: string[] = [];
      while (i < lines.length && /^([-*]|\d+\.)\s+/.test(lines[i])) {
        let item = lines[i].replace(/^([-*]|\d+\.)\s+/, "");
        i += 1;
        while (i < lines.length && /^\s{2,}\S/.test(lines[i])) item += " " + lines[i++].trim();
        items.push(`<li>${inline(item)}</li>`);
      }
      const tag = ordered ? "ol" : "ul";
      html.push(`<${tag}>\n${items.join("\n")}\n</${tag}>`);
      continue;
    }
    if (line.startsWith(">")) {
      const parts: string[] = [];
      while (i < lines.length && lines[i].startsWith(">")) parts.push(lines[i++].replace(/^>\s?/, ""));
      html.push(`<p class="aside">${inline(parts.join(" "))}</p>`);
      continue;
    }
    const para: string[] = [];
    while (i < lines.length && !isBlank(lines[i]) && !(para.length && startsBlock(lines[i]))) para.push(lines[i++].trim());
    const text = para.join(lang === "en" ? " " : "");
    const last = headings[headings.length - 1];
    if (last && !last.firstParagraph) last.firstParagraph = text;
    html.push(`<p>${inline(text)}</p>`);
  }
  return { html: html.join("\n"), headings };
}

/** Plain text of inline Markdown, for meta tags and JSON-LD. */
export function plain(text: string): string {
  return text
    .replace(/`([^`]+)`/g, "$1")
    .replace(/\[([^\]]+)\]\([^)]*\)/g, "$1")
    .replace(/\*\*([^*]+)\*\*/g, "$1")
    .replace(/\*([^*]+)\*/g, "$1");
}
