// Puts the interaction suites' parts together again, once each has run in a job of its own.
//   node e2e/parts.mjs <folder of the parts' reports>
// Red when a suite has no report, when a screen or section of one was in no part, when a
// check failed, or when a known finding no longer fails anywhere (remove it from known.json).
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

export const SCRIPTED = ["matrix", "phases", "actions", "client", "watch", "collection", "figures", "menus", "boards", "gift"];

/** What is wrong with `reports`, the parts' JSON, for the findings `known` on `platform`. */
export function gaps(reports, known, platform = process.platform) {
  const out = [];
  for (const suite of SCRIPTED) {
    const parts = reports.filter((r) => r.suite === suite);
    if (!parts.length) { out.push(`${suite}: no report`); continue; }
    const ran = new Set(parts.flatMap((p) => p.ran));
    for (const name of new Set(parts.flatMap((p) => p.asked))) if (!ran.has(name)) out.push(`${suite}: "${name}" was in no part`);
    const failed = parts.reduce((n, p) => n + p.failed, 0);
    if (failed) out.push(`${suite}: ${failed} failed`);
    for (const k of known.filter((k) => k.suite === suite && (!k.platform || k.platform === platform))) {
      const hits = parts.flatMap((p) => p.hits).filter(([match]) => match === k.match).reduce((n, [, h]) => n + h, 0);
      if (!hits) out.push(`${suite}: known finding no longer fails, remove it from e2e/known.json: ${k.match} (${k.why})`);
    }
  }
  return out;
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const here = path.dirname(fileURLToPath(import.meta.url));
  const files = fs.readdirSync(process.argv[2], { recursive: true }).map(String).filter((f) => SCRIPTED.includes(path.basename(f, ".json")) && f.endsWith(".json"));
  const reports = files.map((f) => JSON.parse(fs.readFileSync(path.join(process.argv[2], f), "utf8")));
  const found = gaps(reports, JSON.parse(fs.readFileSync(path.join(here, "known.json"), "utf8")));
  console.log(`${reports.length} reports, ${reports.reduce((n, r) => n + r.checks, 0)} checks`);
  for (const g of found) console.log(`- ${g}`);
  process.exit(found.length ? 1 : 0);
}
