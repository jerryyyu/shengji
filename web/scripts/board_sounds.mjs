// Cuts the sound files (each board's, the app's own, the gift's) from rendered takes and measures them into the manifest.
//   node scripts/board_sounds.mjs <folder of WAVs> [board, app or gift ...]
// For each sound of src/boards/sounds/manifest.json it reads <from>_0.wav, <from>_1.wav, ... (mono, 44.1 kHz,
// 32-bit float; `cut`'s part of each), joins a board's takes into public/sounds/boards/<board>.m4a, and writes back where each take lies,
// how loud the file decodes and its hash. `when`, `at`, `gain`, `from`, `cut` and a file's `kbps` are yours to edit; the rest is written here.
// Needs macOS (afconvert). Then: npx vitest run src/boards/sounds
import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { existsSync, mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const RATE = 44100;
const LEAD = 50;
const GAP = 60;
const KBPS = 56;
const WEB = fileURLToPath(new URL("..", import.meta.url));
const MANIFEST = join(WEB, "src/boards/sounds/manifest.json");

const [from, ...only] = process.argv.slice(2);
if (!from) throw new Error("which folder of WAVs?");
const samples = (ms) => Math.round((ms * RATE) / 1000);
const ms = (n) => Math.round((n * 1e4) / RATE) / 10;

function readWav(file) {
  const b = readFileSync(file);
  let at = 12;
  let format = "";
  while (at + 8 <= b.length) {
    const id = b.toString("latin1", at, at + 4);
    const size = b.readUInt32LE(at + 4);
    const body = at + 8;
    if (id === "fmt ") format = [b.readUInt16LE(body), b.readUInt16LE(body + 2), b.readUInt32LE(body + 4), b.readUInt16LE(body + 14)].join();
    if (id === "data") {
      // 3: float; 0xfffe: the same, as afconvert writes it
      if (!/^(3|65534),1,44100,32$/.test(format)) throw new Error(`${file}: mono 44.1 kHz 32-bit float, not ${format}`);
      return Float32Array.from({ length: size / 4 }, (_, i) => b.readFloatLE(body + 4 * i));
    }
    at = body + size + (size % 2);
  }
  throw new Error(`${file}: no sound in it`);
}

function writeWav(file, x) {
  const b = Buffer.alloc(44 + 4 * x.length);
  b.write("RIFF", 0); b.writeUInt32LE(36 + 4 * x.length, 4); b.write("WAVEfmt ", 8);
  b.writeUInt32LE(16, 16); b.writeUInt16LE(3, 20); b.writeUInt16LE(1, 22); b.writeUInt32LE(RATE, 24);
  b.writeUInt32LE(RATE * 4, 28); b.writeUInt16LE(4, 32); b.writeUInt16LE(32, 34); b.write("data", 36); b.writeUInt32LE(4 * x.length, 40);
  x.forEach((v, i) => b.writeFloatLE(v, 44 + 4 * i));
  writeFileSync(file, b);
}

/** The encoder dates each file; without the dates the same takes give the same bytes. */
function undate(file) {
  const b = readFileSync(file);
  for (const box of ["mvhd", "tkhd", "mdhd"]) {
    const at = b.indexOf(box, 0, "latin1");
    if (at > 0) b.fill(0, at + 8, at + (b[at + 4] === 1 ? 24 : 16));
  }
  writeFileSync(file, b);
  return b;
}

const manifest = JSON.parse(readFileSync(MANIFEST, "utf8"));
const work = mkdtempSync(join(tmpdir(), "board-sounds-"));
for (const [board, file] of Object.entries(manifest)) {
  if (only.length && !only.includes(board)) continue;
  const parts = [];
  let at = samples(LEAD);
  for (const sound of Object.values(file.sounds)) {
    sound.takes = [];
    for (let n = 0; existsSync(join(from, `${sound.from}_${n}.wav`)); n++) {
      const [cutAt, long] = sound.cut ?? [0, Infinity];
      const take = readWav(join(from, `${sound.from}_${n}.wav`)).subarray(samples(cutAt), samples(cutAt + long));
      parts.push([at, take]);
      sound.takes.push([ms(at), ms(take.length)]);
      at += take.length + samples(GAP);
    }
    if (!sound.takes.length) throw new Error(`${board}: no ${sound.from}_0.wav in ${from}`);
  }
  const all = new Float32Array(at);
  for (const [start, take] of parts) all.set(take, start);
  const [wav, m4a, back] = [join(work, `${board}.wav`), join(WEB, `public/sounds/boards/${board}.m4a`), join(work, `${board}.back.wav`)];
  writeWav(wav, all);
  execFileSync("afconvert", ["-f", "m4af", "-d", "aac", "-b", `${file.kbps ?? KBPS}000`, "-c", "1", "-q", "127", "-s", "0", wav, m4a]);
  const bytes = undate(m4a);
  execFileSync("afconvert", ["-f", "WAVE", "-d", "LEF32@44100", "-c", "1", m4a, back]);
  const heard = readWav(back);
  for (const sound of Object.values(file.sounds)) {
    const loudest = Math.max(...sound.takes.map(([start, long]) => heard.subarray(samples(start), samples(start + long)).reduce((m, v) => Math.max(m, Math.abs(v)), 0)));
    sound.peak = Math.round(200 * Math.log10(loudest)) / 10;
  }
  file.first = ms(heard.findIndex((v) => Math.abs(v) >= 0.01));
  file.v = createHash("sha256").update(bytes).digest("hex").slice(0, 10);
  console.log(board, `${bytes.length} bytes`, file.v, Object.entries(file.sounds).map(([name, s]) => `${name} x${s.takes.length} ${s.peak} dB`).join(", "));
}
const flat = JSON.stringify(manifest, null, 1).replace(/\[\s+([^[\]{}]*?)\s+\]/g, (_, list) => `[${list.replace(/\s*\n\s*/g, " ")}]`);
writeFileSync(MANIFEST, `${flat}\n`);
