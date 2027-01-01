// @vitest-environment node
/// <reference types="node" />
// The committed report pages, English and Chinese, are the imported reports,
// whole and unedited, say the same thing and ask nothing of any other site.
import { createHash } from "node:crypto";
import { existsSync, readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
// @ts-expect-error jsdom ships no types and the repo has none
import { JSDOM, VirtualConsole } from "jsdom";
import { describe, expect, it } from "vitest";
import { EDITIONS, FONT_FILES, REPORT_LANGS, ReportError, reportUrl, contentOf, mediaFiles, problems, reportContent, reportPage } from "./page";

const PUBLIC = fileURLToPath(new URL("../../public", import.meta.url));
const PAGES = REPORT_LANGS.map((lang) => {
  const page = readFileSync(join(PUBLIC, EDITIONS[lang].path, "index.html"), "utf8");
  return { lang, page, content: contentOf(page), edition: EDITIONS[lang] };
});
const [{ content }, { content: chinese }] = PAGES;
interface Replay { title: string; plays: unknown[]; belief: unknown; cands: unknown; stakes: { att: number[] }; hand: unknown; tricks: unknown }
const replaysOf = (html: string): Replay[] => JSON.parse(/<script type="application\/json" id="rp-data">([\s\S]*?)<\/script>/.exec(html)![1]);
const hashOf = (folder: string, file: string) => createHash("sha256").update(readFileSync(join(PUBLIC, "report", folder, file))).digest("hex").slice(0, 8);
const fonts = FONT_FILES.map((file) => ({ file, hash: hashOf("fonts", file) }));
const media = readdirSync(join(PUBLIC, "report", "media")).map((file) => ({ file, hash: hashOf("media", file) }));

describe.each(PAGES)("the committed report at $edition.path", ({ lang, page, content, edition }) => {
  it("is what the import writes from its own content and the fonts beside it", () => {
    expect(reportPage(lang, content, fonts, media) === page, "run npm run report -- <english.html> <chinese.html>; never edit the page").toBe(true);
  });

  it("is whole: one h1, every section its contents list names, its replays, and the citation at the end", () => {
    expect(problems(content)).toEqual([]);
    const toc = /<nav class="toc"[\s\S]*?<\/nav>/.exec(content)![0];
    const listed = [...toc.matchAll(/href="#([^"]+)"/g)].map((m) => m[1]);
    expect(listed.length).toBeGreaterThanOrEqual(8);
    for (const id of listed) expect(content).toMatch(new RegExp(`<section[^>]* id="${id}"`));
    const replays = replaysOf(content);
    expect(replays.length).toBeGreaterThanOrEqual(4);
    for (const r of replays) expect(r.plays.length, r.title).toBeGreaterThan(1);
    expect(content).toContain(reportUrl("en"));
    for (const [, js] of content.matchAll(/<script>([\s\S]*?)<\/script>/g)) expect(() => new Function(js)).not.toThrow();
  });

  it("is a document: its language, a viewport, its address, a description and a preview picture that exists", () => {
    expect(page.startsWith(`<!doctype html>\n<html lang="${edition.hreflang}">\n<head>\n<meta charset="utf-8">\n<meta name="viewport" content="width=device-width,`)).toBe(true);
    expect(page.slice(0, page.indexOf("</head>")).match(/<title>/g)).toHaveLength(1);
    expect(page).toContain(`<link rel="canonical" href="${reportUrl(lang)}" />`);
    for (const l of REPORT_LANGS) expect(page).toContain(`<link rel="alternate" hreflang="${EDITIONS[l].hreflang}" href="${reportUrl(l)}" />`);
    for (const l of REPORT_LANGS) expect(page.includes(`<a href="${EDITIONS[l].path}" hreflang=`)).toBe(l !== lang);
    expect(/<meta name="description" content="([^"]+)">/.exec(page)![1].length).toBeLessThanOrEqual(170);
    const article = JSON.parse(/<script type="application\/ld\+json">([\s\S]*?)<\/script>/.exec(page)![1]);
    const byline = /<p class="by">([^<]*)<\/p>/.exec(content)![1];
    for (const { name } of article.author) expect(byline).toContain(name);
    expect(readFileSync(join(PUBLIC, edition.image)).subarray(0, 3)).toEqual(Buffer.from([0xff, 0xd8, 0xff]));
  });

  it("names each film and picture by the hash of the file beside it, so it can be cached for good", () => {
    const shown = mediaFiles(content);
    expect(shown.length).toBeGreaterThan(0);
    expect(shown).toEqual(shown.map(({ file }) => ({ file, hash: hashOf("media", file) })));
    const films = ["agent-bus", lang === "en" ? "tldr" : "tldr-zh"];
    expect(new Set(shown.map((m) => m.file))).toEqual(new Set(films.flatMap((f) => [`${f}.jpg`, `${f}.mp4`])));
    // the two editions between them show every file in the folder
    expect(readdirSync(join(PUBLIC, "report", "media")).sort()).toEqual(["agent-bus", "tldr", "tldr-zh"].flatMap((f) => [`${f}.jpg`, `${f}.mp4`]).sort());
  });

  it("plays a film only when asked: controls, a poster, a fixed shape, words for it, and nothing fetched before", () => {
    const films = content.match(/<video[^>]*>/g) ?? [];
    expect(films).toHaveLength(2);
    for (const film of films) {
      for (const part of [" controls", " playsinline", ' preload="none"', ' poster="', ' width="1600" height="900"']) expect(film).toContain(part);
      expect(film.replace(/ aria-label="[^"]*"/, "")).not.toMatch(/ (?:autoplay|loop)\b/);
      expect(/ aria-label="([^"]+)"/.exec(film)![1].length).toBeGreaterThan(80);
    }
  });

  it("loads only its own fonts, each with its licence beside it", () => {
    const loads = [...page.matchAll(/(?:url\(|<link rel="(?:preload|stylesheet)"[^>]*href=")([^)"]+)/g)].map((m) => m[1]).filter((u) => !u.startsWith("#"));
    expect(new Set(loads)).toEqual(new Set(fonts.filter((f) => lang === "en" || !f.file.startsWith("newsreader")).map((f) => `/report/fonts/${f.file}?v=${f.hash}`)));
    expect(readdirSync(join(PUBLIC, "report", "fonts")).filter((f) => f.startsWith("OFL-")).sort()).toEqual(["OFL-IBMPlexMono.txt", "OFL-Newsreader.txt", "OFL-SchibstedGrotesk.txt"]);
    for (const { file } of fonts) expect(existsSync(join(PUBLIC, "report", "fonts", file)), file).toBe(true);
  });
});

describe("the Chinese report", () => {
  it("is the English one in Chinese: the same sections, figures, links, replays and curves", () => {
    const all = (html: string, re: RegExp) => [...html.matchAll(re)].map((m) => m[1]);
    for (const re of [/<section[^>]* id="([^"]+)"/g, /\sviewBox="([^"]+)"/g, /<path[^>]*\sd="([^"]+)"/g, /<circle[^>]*\sc[xy]="([^"]+)"/g, /href="([^"]+)"/g]) {
      expect(all(chinese.replaceAll("ct=tech-report-zh-", "ct=tech-report-"), re)).toEqual(all(content, re));
    }
    const facts = (html: string) => replaysOf(html).map(({ plays, belief, cands, stakes, hand, tricks }) => ({ plays, belief, cands, att: stakes.att, hand, tricks }));
    expect(facts(chinese)).toEqual(facts(content));
    for (const r of replaysOf(chinese)) expect(r.title).toMatch(/[\u4e00-\u9fff]/);
  });
});

describe.each(PAGES)("the replays at $edition.path", ({ page }) => {
  /** The notes on screen after picking each play in turn. jsdom lets its own
   *  rule for `hidden` beat a page's class, which no browser does, so the
   *  notes and the page's rules trade that attribute for a stand-in first. */
  function notesShown(html: string): string[][] {
    const { window } = new JSDOM(html.replaceAll("[hidden", "[data-hidden"), { runScripts: "dangerously", pretendToBeVisual: true, virtualConsole: new VirtualConsole(),
      beforeParse: (w: Window) => { w.matchMedia ??= ((media: string) => ({ matches: false, media, addEventListener() {}, removeEventListener() {} })) as unknown as typeof w.matchMedia; } });
    const { document } = window;
    const shown = [...document.querySelectorAll<HTMLButtonElement>(".rp-pick button")].map((pick) => {
      pick.click();
      const notes = [...document.querySelectorAll<HTMLElement>(".nar")];
      const away = notes.filter((n) => n.hidden);
      for (const n of away) { n.hidden = false; n.dataset.hidden = ""; }
      const on = notes.filter((n) => window.getComputedStyle(n).display !== "none").map((n) => n.id);
      for (const n of away) { n.hidden = true; delete n.dataset.hidden; }
      return on;
    });
    window.close();
    return shown;
  }

  it("show one play's notes at a time: the picked play's", () => {
    const shown = notesShown(page);
    expect(shown.length).toBeGreaterThanOrEqual(4);
    for (const notes of shown) expect(notes).toHaveLength(1);
    expect(new Set(shown.flat()).size).toBe(shown.length);
  });

  it("would show every play's notes without the page's rule for hidden", () => {
    const rule = "[hidden]:not([hidden=until-found i]){display:none!important}";
    expect(page).toContain(rule);
    for (const notes of notesShown(page.replace(rule, ""))) expect(notes.length).toBeGreaterThan(1);
  });
});

describe("the import", () => {
  const small = '<style>:root{--paper:#ffffff}:root[data-theme="dark"]{--paper:#000000}</style>\n<main class="v2"><h1>x</h1></main>\n<script>void 0;</script>';
  const fragment = `<title>T</title>\n<meta name="claude:x" content="y">\n<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=X">\n${content}\n`;

  it("takes off the title, the host's meta tag and the font link, and nothing else", () => {
    expect(reportContent(fragment)).toBe(content);
  });

  it("finds nothing wrong with a small whole report", () => {
    expect(problems(small)).toEqual([]);
    expect(contentOf(reportPage("en", small, fonts, []))).toBe(small);
  });

  it("takes a film and its poster from the report's own media folder, and from nowhere else", () => {
    const film = (src: string, poster: string) => small.replace("</main>", `<video controls preload="none" poster="${poster}"><source src="${src}" type="video/mp4"></video></main>`);
    const own = film("/report/media/loop.mp4?v=1a", "/report/media/loop.jpg?v=2b");
    expect(problems(own)).toEqual([]);
    expect(mediaFiles(own)).toEqual([{ file: "loop.jpg", hash: "2b" }, { file: "loop.mp4", hash: "1a" }]);
    const written = `<title>T</title>\n${film("report/media/loop.mp4", "report/media/loop.jpg")}`;
    expect(reportContent(written, [{ file: "loop.mp4", hash: "1a" }, { file: "loop.jpg", hash: "2b" }])).toBe(own);
    expect(() => reportContent(written, [{ file: "loop.mp4", hash: "1a" }])).toThrow(ReportError);
    expect(problems(film("/report/media/loop.mp4", "/report/media/loop.jpg?v=2b")), "no hash").toHaveLength(1);
    expect(problems(film("https://example.com/loop.mp4", "/report/media/loop.jpg?v=2b"))).toHaveLength(1);
    expect(problems(film("/report/media/loop.mp4?v=1a", "//example.com/loop.jpg"))).toHaveLength(1);
  });

  it.each([
    ["a film that isn't there", "/report/media/missing.mp4?v=deadbeef"],
    ["an old hash", "/report/media/loop.mp4?v=0ld"],
  ])("refuses %s, even with the address already written out", (_, src) => {
    const film = (at: string) => small.replace("</main>", `<video src="${at}"></video></main>`);
    const real = [{ file: "loop.mp4", hash: "1a" }];
    expect(contentOf(reportPage("en", film("/report/media/loop.mp4?v=1a"), fonts, real))).toBe(film("/report/media/loop.mp4?v=1a"));
    const given = reportContent(`<title>T</title>\n${film(src)}`, real);
    expect(() => reportPage("en", given, fonts, real)).toThrow(ReportError);
  });

  it.each([
    ["a single-quoted picture", "<img src='https://example.com/x.png'>"],
    ["an unquoted picture", "<img src=https://example.com/x.png>"],
    ["a sharper picture in srcset", '<img src="/report/media/x.png?v=1" srcset="/report/media/x.png?v=1 1x, https://example.com/x.png 2x">'],
    ["only a srcset", '<img srcset="https://example.com/x.png 2x">'],
    ["a poster", "<video poster='https://example.com/x.jpg'></video>"],
    ["a picture in a style attribute", `<p style='background:url("https://example.com/x.png")'>x</p>`],
    ["an SVG image", "<svg><image href='//example.com/x.png'/></svg>"],
    ["a frame", "<iframe srcdoc='<p>x'></iframe>"],
    ["a dead link in single quotes", "<a href='#gone'>x</a>"],
    ["a dead link without quotes", "<a href=#gone>x</a>"],
  ])("refuses %s", (_, html) => {
    expect(problems(small.replace("</main>", `${html}</main>`))).toHaveLength(1);
  });

  it("refuses a report that is cut short, has two h1s, a dead link, or loads something from elsewhere", () => {
    for (const bad of [small.slice(0, small.length / 2), small.replace("</main>", "<h1>x</h1></main>"), small.replace("</main>", '<a href="#nowhere">x</a></main>'),
      small.replace("</main>", '<img src="https://example.com/x.png"></main>'), small.replace("</style>", "@import 'https://example.com/x.css';</style>")]) {
      expect(() => reportPage("en", bad, fonts, [])).toThrow(ReportError);
    }
  });
});
