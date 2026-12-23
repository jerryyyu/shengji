// Imports the tech report: takes the built HTML fragment and writes
// public/report/index.html (see src/report/page.ts for what it adds). It
// refuses a fragment that is cut short, loads anything from elsewhere or has
// other than one h1. A film or picture is self-hosted: the fragment names it as
// /report/media/<file> and the file goes in public/report/media/.
//
//   node --experimental-strip-types scripts/import_report.ts <built.html>
//   npm run report -- <built.html>
/// <reference types="node" />
import { createHash } from "node:crypto";
import { existsSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { FONT_FILES, mediaFiles, reportContent, reportPage } from "../src/report/page.ts";

const OUT = join(dirname(fileURLToPath(import.meta.url)), "..", "public", "report");
const source = process.argv[2];
if (!source) {
  console.error("usage: npm run report -- <built.html>");
  process.exit(2);
}
const fonts = FONT_FILES.map((file) => ({ file, hash: createHash("sha256").update(readFileSync(join(OUT, "fonts", file))).digest("hex").slice(0, 8) }));
const content = reportContent(readFileSync(source, "utf8"));
const page = reportPage(content, fonts);
const missing = mediaFiles(content).filter((file) => !existsSync(join(OUT, "media", file)));
if (missing.length) throw new Error(`put these in public/report/media/ first: ${missing.join(", ")}`);
writeFileSync(join(OUT, "index.html"), page);
console.log(`report: ${Buffer.byteLength(page)} bytes written`);
