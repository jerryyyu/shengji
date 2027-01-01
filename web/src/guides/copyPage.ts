// A guide with `copy: yes` can be pasted into an AI coding tool: a button
// copies the whole page as Markdown, and each code block has a Copy of its
// own. The Markdown is a file beside the page (`<page>.md`), made from the
// guide's source, which llms.txt links too; it sends its reader to the
// open-shengji repo's own README and SPEC.md for everything the page leaves out.

import { SITE_ORIGIN } from "../siteOrigin.ts";
import type { Lang } from "./cards.ts";
import { plain, type FrontMatter } from "./markdown.ts";

const RAW = "https://raw.githubusercontent.com/jerryyyu/open-shengji/main";

const T = {
  en: { page: "Copy this page for your AI", code: "Copy", done: "Copied" },
  zh: { page: "复制本页给 AI", code: "复制", done: "已复制" },
  hant: { page: "複製本頁給 AI", code: "複製", done: "已複製" },
} as const satisfies Record<Lang, unknown>;

/** The guide as plain Markdown: absolute links, and each figure as its caption. */
export function pageMarkdown(meta: FrontMatter, body: string, path: string): string {
  const text = body
    .replace(/```cards\n([\s\S]*?)```/g, (_, fields: string) => `> ${/^caption: (.*)$/m.exec(fields)?.[1] ?? ""}`)
    .replace(/\]\(\//g, `](${SITE_ORIGIN}/`);
  return `# ${plain(meta.title)}

Source: ${SITE_ORIGIN}${path}

Before writing code, read the two files this page is a short version of. The live server's settings, such as the deal speed, are at ${SITE_ORIGIN}/api/ladder/info.

- README, the commands and the offline test: ${RAW}/README.md
- SPEC, the API, the view, the actions and the rules: ${RAW}/SPEC.md
${text}`;
}

export const COPY_CSS = `
  .copy { position: relative; min-height: 32px; padding: 0 12px; border: 1px solid var(--edge-raised); border-radius: var(--r-s);
          background: var(--raised); color: var(--text); font: 600 var(--fs-14) system-ui, -apple-system, sans-serif; cursor: pointer; }
  .copy::before { content: ""; position: absolute; inset: -6px 0; }
  .copy:focus-visible { outline: 2px solid var(--gold); outline-offset: 2px; }
  .copy-page { margin: 14px 0 0; min-height: var(--ctl-h-sm); }
  .code-block { margin: 12px 0; }
  .code-block .copy { display: block; margin: 0 0 6px auto; }
  .prose .code-block pre.code { margin: 0; }
`;

export function copyPageButton(lang: Lang, path: string): string {
  return `<button type="button" class="copy copy-page" data-copy="${path}.md" aria-live="polite">${T[lang].page}</button>\n`;
}

/** Each code block of the page with its Copy button above it. */
export function withCodeCopy(lang: Lang, html: string): string {
  return html.replace(/<pre class="code">[\s\S]*?<\/pre>/g,
    (pre) => `<div class="code-block"><button type="button" class="copy" aria-live="polite">${T[lang].code}</button>${pre}</div>`);
}

/** Plain ES5. The page's Markdown is fetched on the press; Safari takes the
 *  clipboard only within the press, so it gets the promise, not the text. */
export function copyScript(lang: Lang): string {
  return `<script>(function () {
  var DONE = ${JSON.stringify(T[lang].done)}, clip = navigator.clipboard;
  function text(url) {
    return fetch(url).then(function (r) { if (!r.ok) throw new Error("copy"); return r.text(); });
  }
  function write(b) {
    var url = b.getAttribute("data-copy");
    if (!url) return clip.writeText(b.parentNode.querySelector("code").textContent);
    if (!window.ClipboardItem) return text(url).then(function (t) { return clip.writeText(t); });
    var blob = text(url).then(function (t) { return new Blob([t], { type: "text/plain" }); });
    return clip.write([new ClipboardItem({ "text/plain": blob })]);
  }
  [].forEach.call(document.querySelectorAll(".copy"), function (b) {
    var label = b.textContent, timer;
    if (!clip) { b.hidden = true; return; }
    b.addEventListener("click", function () {
      write(b).then(function () {
        b.textContent = DONE;
        clearTimeout(timer);
        timer = setTimeout(function () { b.textContent = label; }, 2000);
      }, function () {});
    });
  });
})();</script>
`;
}
