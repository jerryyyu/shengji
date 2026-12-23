// Imports the tech report: takes the built HTML fragments, English and Chinese
// together so that neither is left behind, and writes public/report/index.html
// and public/zh/report/index.html (see src/report/page.ts for what it adds). It
// refuses a fragment that is cut short, loads anything from elsewhere or has
// other than one h1. A film or picture is self-hosted: the fragment names it as
// report/media/<file> and the file goes in public/report/media/.
//
//   node --experimental-strip-types scripts/import_report.ts <english.html> <chinese.html>
//   npm run report -- <english.html> <chinese.html>
/// <reference types="node" />
import { createHash } from "node:crypto";
import { existsSync, mkdirSync, readFileSync, readdirSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { EDITIONS, FONT_FILES, REPORT_LANGS, reportContent, reportPage } from "../src/report/page.ts";

const PUBLIC = join(dirname(fileURLToPath(import.meta.url)), "..", "public");
const SHARED = join(PUBLIC, "report");
const sources = process.argv.slice(2);
if (sources.length !== REPORT_LANGS.length) {
  console.error("usage: npm run report -- <english.html> <chinese.html>");
  process.exit(2);
}
const hashed = (folder: string, file: string) => ({ file, hash: createHash("sha256").update(readFileSync(join(SHARED, folder, file))).digest("hex").slice(0, 8) });
const fonts = FONT_FILES.map((file) => hashed("fonts", file));
const media = existsSync(join(SHARED, "media")) ? readdirSync(join(SHARED, "media")).map((file) => hashed("media", file)) : [];
const pages = REPORT_LANGS.map((lang, i) => {
  const content = reportContent(readFileSync(sources[i], "utf8"), media);
  return { lang, page: reportPage(lang, content, fonts, media) };
});
for (const { lang, page } of pages) {
  const dir = join(PUBLIC, EDITIONS[lang].path);
  mkdirSync(dir, { recursive: true });
  writeFileSync(join(dir, "index.html"), page);
  console.log(`${EDITIONS[lang].path}: ${Buffer.byteLength(page)} bytes written`);
}
