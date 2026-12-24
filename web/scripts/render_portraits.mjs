// Draws the invite card's portraits (server/shengji/api/portraits/<companion>/<colour>.png) from the app's own drawings:
// each look's round portrait, 192 px square with a clear ground, as Chromium paints it. Run it after a drawing or a
// palette changes, and commit what it writes.
//   node scripts/render_portraits.mjs [out dir]     CHROME=<path> picks the browser
import { spawnSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { launch } from "../e2e/lib.mjs";

const PX = 192;
const WEB = path.dirname(path.dirname(fileURLToPath(import.meta.url)));
const out = path.resolve(process.argv[2] ?? path.join(WEB, "../server/shengji/api/portraits"));

const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "portraits-"));
const looks = [];
try {
  const entry = path.join(tmp, "entry.ts"), file = path.join(tmp, "looks.mjs");
  fs.writeFileSync(entry, ["kinds", "look"].map((m) => `export * from ${JSON.stringify(path.join(WEB, "src/companion", m))};`).join("\n"));
  const built = spawnSync(path.join(WEB, "node_modules/.bin/rolldown"), [entry, "--file", file, "--format", "esm", "--platform", "browser"], { cwd: WEB, stdio: ["ignore", "ignore", "inherit"] });
  if (built.status !== 0) process.exit(built.status ?? 1);
  const { DRAWINGS, COMPANIONS } = await import(pathToFileURL(file).href);
  for (const [kind, colours] of Object.entries(COMPANIONS)) for (const colour of colours) looks.push({ kind, colour, url: DRAWINGS[kind].portraitUrl(colour, false) });
} finally {
  fs.rmSync(tmp, { recursive: true });
}

const browser = await launch();
let bytes = 0;
try {
  const page = await browser.newPage({ viewport: { width: PX, height: PX }, deviceScaleFactor: 1 });
  for (const { kind, colour, url } of looks) {
    await page.setContent(`<style>body{margin:0}img{display:block}</style><img width="${PX}" height="${PX}" src="${url}">`);
    await page.evaluate(() => document.images[0].decode());
    const png = await page.screenshot({ omitBackground: true });
    fs.mkdirSync(path.join(out, kind), { recursive: true });
    fs.writeFileSync(path.join(out, kind, `${colour}.png`), png);
    bytes += png.length;
  }
} finally {
  await browser.close();
}
console.log(`${looks.length} portraits, ${bytes} bytes, in ${out}`);
