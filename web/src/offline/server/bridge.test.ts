// @vitest-environment node
/// <reference types="node" />
// The release-bot bridge (pybot.ts): the requests the local server sends for
// bot decisions, and SmartBot taking over whenever the bot cannot answer.
//
// Request parity: web/ios/pybot/gen_bridge_fixtures.py ran the recorded solo
// games through server.py with SmartBot as the room bot and recorded, for each
// room-bot decision, the request built from the server's own round. Here the
// same games run on the local server with a stand-in for the native bot that
// answers as SmartBot does, so the games unfold as recorded; every request it
// receives must match, digest by digest, and every frame must still match the
// server_sessions_start fixture.
import { describe, expect, it, vi } from "vitest";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { gunzipSync } from "node:zlib";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { SmartBot, viewFor } from "../bot";
import type { Card } from "../engine/cards";
import { VirtualClock } from "./clock";
import { HUMAN_SEAT, HumanDriver } from "./driver";
import { DECISION_LIMIT, type DecisionRequest, MAX_FAILURES, type RemoteBot, nativeRemoteBot, parseResponse } from "./pybot";
import { LocalServer } from "./server";
import { LocalSocket } from "./socket";

const DIR = fileURLToPath(new URL("../fixtures", import.meta.url));

type Frame = Record<string, unknown> & { type: string };
interface GameRecord {
  seed: number;
  rounds: number;
  config: { startLevel: string | null; throws: boolean };
  requests: number;
  digests: string;
}
interface SessionRecord {
  seed: number;
  frames: number;
  digests: string;
}

function sortKeys(v: unknown): unknown {
  if (Array.isArray(v)) return v.map(sortKeys);
  if (v !== null && typeof v === "object") {
    const o = v as Record<string, unknown>;
    return Object.fromEntries(Object.keys(o).sort().map((k) => [k, sortKeys(o[k])]));
  }
  return v;
}

/** json.dumps(sort_keys=True, separators=(",", ":"), ensure_ascii=True). */
function canonical(msg: unknown): string {
  return JSON.stringify(sortKeys(msg)).replace(/[\u0080-￿]/g, (c) => "\\u" + c.charCodeAt(0).toString(16).padStart(4, "0"));
}

const digest = (msg: unknown) => createHash("sha256").update(canonical(msg)).digest("hex").slice(0, 8);

/** A request as the round describes it: without its token, the verdicts it
 *  carries and the table's Bots level (server.py's round has no level). */
function roundPart(req: DecisionRequest): DecisionRequest {
  const { token: _token, settle: _settle, level: _level, ...rest } = req;
  return rest;
}

/** Every verdict the gate reached, in order: those sent on requests and those still queued. */
function verdictsOf(requests: DecisionRequest[], server: LocalServer): Map<string, boolean[]> {
  const out = new Map<string, boolean[]>();
  const all = [...requests.flatMap((r) => r.settle ?? []), ...server.remote!.unsent()];
  for (const [token, committed] of all) out.set(token, [...(out.get(token) ?? []), committed]);
  return out;
}

function normalize(msg: Frame): Frame {
  const out: Frame = { ...msg };
  if ("room" in out) out.room = "ROOM";
  if (out.type === "resume") out.token = "TOKEN";
  if (out.type === "chat") out.t = 0;
  if (out.type === "chat_history") {
    out.messages = (out.messages as Frame[]).map((m) => ({ ...m, room: "ROOM", t: 0 }));
  }
  return out;
}

function readLines(name: string): string[] {
  return gunzipSync(readFileSync(join(DIR, name))).toString("utf8").split("\n").filter((l) => l.length);
}

/** A stand-in for the native bot: `answer` decides, from the live round. */
function standIn(answer: (req: DecisionRequest) => Promise<Card[] | null>): RemoteBot & { requests: DecisionRequest[] } {
  const requests: DecisionRequest[] = [];
  return {
    requests,
    ready: () => true,
    decide: (req) => {
      requests.push(structuredClone(req));
      return answer(req);
    },
  };
}

interface Session {
  frames: Frame[];
  server: LocalServer;
  ended: boolean;
}

async function playSession(
  seed: number,
  rounds: number,
  config: { startLevel: string | null; throws: boolean; botLevel?: string | undefined },
  makeRemote: (server: () => LocalServer, clock: VirtualClock) => RemoteBot | null,
): Promise<Session> {
  const clock = new VirtualClock();
  let server: LocalServer | null = null;
  server = new LocalServer({ clock, seed: () => seed, remote: makeRemote(() => server!, clock) });
  const liveRound = () => [...server!.rooms.values()][0]?.round ?? null;
  const driver = new HumanDriver(rounds, liveRound, config.throws);
  const socket = new LocalSocket(server);
  const frames: Frame[] = [];
  let done = false;
  socket.onopen = () => {
    const create: Record<string, unknown> = { type: "create_room", name: "You", start: true };
    if (config.startLevel !== null) create.start_level = config.startLevel;
    if (config.botLevel !== undefined) create.bot_level = config.botLevel;
    socket.send(JSON.stringify(create));
  };
  socket.onmessage = (ev) => {
    const msg = JSON.parse(ev.data as string) as Frame;
    frames.push(normalize(msg));
    if (msg.type === "left" || msg.type === "error") {
      done = true;
      return;
    }
    for (const action of driver.react(msg)) socket.send(JSON.stringify(action));
  };
  await clock.run(() => done || frames.length > 20_000);
  return { frames, server, ended: done };
}

/** SmartBot's answer on the live round, as the room's own SmartBot would give it. */
function smartAnswer(server: () => LocalServer) {
  const bot = new SmartBot();
  return (req: DecisionRequest): Card[] | null => {
    const rnd = [...server().rooms.values()][0].round!;
    const view = viewFor(rnd, req.seat);
    if (req.kind === "declare") return bot.declare(view, req.final ?? false);
    return req.kind === "bury" ? bot.bury(view) : bot.play(view);
  };
}

const levelFor = (seat: number, table: string) => (seat % 2 === HUMAN_SEAT % 2 ? "advanced" : table);

describe("release-bot requests vs server.py's rounds", () => {
  const [headerLine, ...lines] = readLines("bridge_requests.jsonl.gz");
  const header = JSON.parse(headerLine) as { format: number; games: number; stats: Record<string, number> };
  const sessions = new Map<number, SessionRecord>();
  for (const l of readLines("server_sessions_start.jsonl.gz").slice(1)) {
    const rec = JSON.parse(l) as SessionRecord;
    sessions.set(rec.seed, rec);
  }

  it("sends the request the server's round describes, for every bot decision", async () => {
    expect(header.format).toBe(1);
    expect(lines.length).toBe(header.games);
    const mismatches: string[] = [];
    const counts: Record<string, number> = { games: 0, requests: 0 };
    for (const line of lines) {
      const rec = JSON.parse(line) as GameRecord;
      let remote: ReturnType<typeof standIn> | null = null;
      const { frames, server } = await playSession(rec.seed, rec.rounds, rec.config, (server) => {
        const answer = smartAnswer(server);
        remote = standIn((req) => Promise.resolve(answer(req)));
        return remote;
      });
      const requests = remote!.requests;
      counts.games += 1;
      counts.requests += requests.length;
      for (const r of requests) {
        counts[r.kind] = (counts[r.kind] ?? 0) + 1;
        expect(r.seat).not.toBe(HUMAN_SEAT);
      }
      // a table that names no Bots plays Standard, and the person's partner Advanced
      expect(requests.every((r) => r.level === levelFor(r.seat, "standard"))).toBe(true);
      const got = requests.map((r) => digest(roundPart(r))).join("");
      // every answer was played, so every decision is committed, exactly once
      const verdicts = verdictsOf(requests, server);
      expect(requests.every((r) => verdicts.get(r.token!)?.join() === "true")).toBe(true);
      expect(server.remote!.open.size).toBe(0);
      if (got !== rec.digests) {
        let i = 0;
        while (i < requests.length && got.slice(8 * i, 8 * i + 8) === rec.digests.slice(8 * i, 8 * i + 8)) i++;
        mismatches.push(`seed ${rec.seed}: ${requests.length}/${rec.requests} requests, first difference at ${i}: ` +
          (i < requests.length ? canonical(roundPart(requests[i])).slice(0, 400) : "(none)"));
      }
      // the bridge leaves the game itself exactly as server.py plays it
      const session = sessions.get(rec.seed)!;
      expect(frames.map(digest).join("")).toBe(session.digests);
      if (mismatches.length >= 3) break;
    }
    console.log(JSON.stringify({ bridge: counts }));
    expect(mismatches).toEqual([]);
    expect(counts.declare).toBe(header.stats.declare);
    expect(counts.bury).toBe(header.stats.bury);
    expect(counts.play).toBe(header.stats.play);
  }, 600_000);
});

describe("the table's Bots level", () => {
  const seed = 20261112;

  it("names the table's level for the opponents, Advanced for the partner, and changes nothing else", async () => {
    const sessions: Record<string, { frames: Frame[]; requests: DecisionRequest[] }> = {};
    for (const botLevel of [undefined, "standard", "advanced"]) {
      let remote: ReturnType<typeof standIn> | null = null;
      const { frames } = await playSession(seed, 1, { startLevel: null, throws: false, botLevel }, (server) => {
        const answer = smartAnswer(server);
        remote = standIn((req) => Promise.resolve(answer(req)));
        return remote;
      });
      sessions[botLevel ?? "none"] = { frames, requests: remote!.requests };
    }
    expect(sessions.none.requests.length).toBeGreaterThan(50);
    expect(sessions.none.requests.every((r) => r.level === levelFor(r.seat, "standard"))).toBe(true);
    expect(sessions.standard.requests.every((r) => r.level === levelFor(r.seat, "standard"))).toBe(true);
    expect(sessions.advanced.requests.every((r) => r.level === "advanced")).toBe(true);
    // the same game at either level: the same frames and the same rounds asked about
    for (const level of ["standard", "advanced"]) {
      expect(sessions[level].frames.map(digest)).toEqual(sessions.none.frames.map(digest));
      expect(sessions[level].requests.map((r) => digest(roundPart(r))))
        .toEqual(sessions.none.requests.map((r) => digest(roundPart(r))));
    }
  }, 60_000);

  it("refuses an unknown level before making a table", async () => {
    const { frames, server } = await playSession(seed, 1, { startLevel: null, throws: false, botLevel: "expert" }, () => null);
    expect(frames).toEqual([{ type: "error", code: "bad_setting", message: "Bots is Beginner, Standard or Advanced." }]);
    expect(server.rooms.size).toBe(0);
  });

  it("keeps the level when you rejoin the table", async () => {
    const clock = new VirtualClock();
    let server: LocalServer | null = null;
    const answer = smartAnswer(() => server!);
    const remote = standIn((req) => Promise.resolve(answer(req)));
    server = new LocalServer({ clock, seed: () => seed, remote, autoplay: true });
    let room = "";
    let token = "";
    const first = new LocalSocket(server);
    first.onopen = () => first.send(JSON.stringify({ type: "create_room", name: "You", start: true, bot_level: "advanced" }));
    first.onmessage = (ev) => {
      const msg = JSON.parse(ev.data as string) as Frame;
      if (msg.type === "room") room = msg.room as string;
      if (msg.type === "resume") token = msg.token as string;
    };
    await clock.run(() => remote.requests.length >= 10);
    first.close();
    const before = remote.requests.length;
    let roundEnd = false;
    const again = new LocalSocket(server);
    again.onopen = () => again.send(JSON.stringify({ type: "table_join", code: room, token }));
    again.onmessage = (ev) => {
      const msg = JSON.parse(ev.data as string) as Frame;
      if (msg.type === "state" && msg.phase === "round_end") roundEnd = true;
    };
    await clock.run(() => roundEnd);
    expect(roundEnd).toBe(true);
    expect(remote.requests.length).toBeGreaterThan(before);
    expect(remote.requests.every((r) => r.level === "advanced")).toBe(true);
  }, 60_000);
});

describe("SmartBot takes over when the release bot cannot answer", () => {
  const config = { startLevel: null, throws: false };
  const seed = 20261112;

  async function baseline(): Promise<Frame[]> {
    return (await playSession(seed, 1, config, () => null)).frames;
  }

  it("plays the whole game with SmartBot when the bot never answers, one limit per stall", async () => {
    let remote: ReturnType<typeof standIn> | null = null;
    const { frames, server, ended } = await playSession(seed, 1, config, () => {
      remote = standIn(() => new Promise<Card[] | null>(() => {}));
      return remote;
    });
    expect(ended).toBe(true);
    // the first call stalls past its limit; after that the bot is busy, never asked again
    expect(remote!.requests.length).toBe(1);
    expect(server.remote!.stats.timeout).toBe(1);
    expect(server.remote!.stats.busy).toBe(0);
    // the stalled decision is dropped; its verdict waits for the next request
    expect(server.remote!.unsent()).toEqual([[remote!.requests[0].token, false]]);
    expect(frames.some((f) => f.type === "state" && f.phase === "round_end")).toBe(true);
  }, 60_000);

  it("falls back on errors and stops asking after repeated failures", async () => {
    const want = await baseline();
    let remote: ReturnType<typeof standIn> | null = null;
    const { frames, server } = await playSession(seed, 1, config, () => {
      remote = standIn(() => Promise.reject(new Error("interpreter crashed")));
      return remote;
    });
    expect(remote!.requests.length).toBe(MAX_FAILURES);
    expect(server.remote!.stats.error).toBe(MAX_FAILURES);
    const verdicts = verdictsOf(remote!.requests, server);
    expect(remote!.requests.map((r) => verdicts.get(r.token!)?.join())).toEqual(["false,false,false", "false,false", "false"]);
    expect(frames.map(digest)).toEqual(want.map(digest));
  }, 60_000);

  it("refuses an illegal answer and plays SmartBot's move instead", async () => {
    const want = await baseline();
    let remote: ReturnType<typeof standIn> | null = null;
    const { frames, server } = await playSession(seed, 1, config, (srv) => {
      const answer = smartAnswer(srv);
      remote = standIn((req) => Promise.resolve(req.kind === "play" ? ["BJ", "BJ", "BJ"] : answer(req)));
      return remote;
    });
    const plays = remote!.requests.filter((r) => r.kind === "play").length;
    expect(plays).toBe(MAX_FAILURES);
    expect(server.remote!.stats.invalid).toBe(MAX_FAILURES);
    // declarations were played and committed; the illegal plays were dropped
    const verdicts = verdictsOf(remote!.requests, server);
    for (const r of remote!.requests) expect(verdicts.get(r.token!)).toEqual([r.kind !== "play"]);
    expect(frames.map(digest)).toEqual(want.map(digest));
  }, 60_000);

  it("uses the bot's answers when they come in time, and drops a late one", async () => {
    let remote: ReturnType<typeof standIn> | null = null;
    let lateOnce = true;
    const { frames, server, ended } = await playSession(seed, 1, config, (srv, clock) => {
      const answer = smartAnswer(srv);
      remote = standIn((req) => {
        const cards = answer(req);
        if (req.kind === "play" && lateOnce) {
          lateOnce = false;
          // answers after the play limit: SmartBot has already played that turn
          return new Promise((resolve) => clock.setTimeout(() => resolve(cards), DECISION_LIMIT.play + 1));
        }
        return Promise.resolve(cards);
      });
      return remote;
    });
    expect(ended).toBe(true);
    const stats = server.remote!.stats;
    expect(stats.timeout).toBe(1);
    expect(stats.answered).toBeGreaterThan(50);
    expect(stats.answered + stats.timeout + stats.busy).toBe(stats.asked);
    // the late play is dropped, every other answer committed, each exactly once
    const late = remote!.requests.find((r) => r.kind === "play")!;
    const verdicts = verdictsOf(remote!.requests, server);
    for (const r of remote!.requests) expect(verdicts.get(r.token!)).toEqual([r !== late]);
    expect(server.remote!.open.size).toBe(0);
    expect(frames.some((f) => f.type === "state" && f.phase === "round_end")).toBe(true);
  }, 60_000);

  it("under autoplay plays a whole round with nobody at the table, asking only for bot seats", async () => {
    const clock = new VirtualClock();
    let server: LocalServer | null = null;
    const answer = smartAnswer(() => server!);
    const remote = standIn((req) => Promise.resolve(answer(req)));
    server = new LocalServer({ clock, seed: () => seed, remote, autoplay: true });
    const socket = new LocalSocket(server);
    let roundEnd = false;
    socket.onopen = () => socket.send(JSON.stringify({ type: "create_room", name: "You", start: true }));
    socket.onmessage = (ev) => {
      const msg = JSON.parse(ev.data as string) as Frame;
      if (msg.type === "state" && msg.phase === "round_end") roundEnd = true;
    };
    await clock.run(() => roundEnd);
    expect(roundEnd).toBe(true);
    expect(remote.requests.filter((r) => r.kind === "play").length).toBeGreaterThan(20);
    expect(remote.requests.every((r) => r.seat !== HUMAN_SEAT)).toBe(true);
  }, 60_000);

  it("finds no plugin in a browser or in node", () => {
    expect(nativeRemoteBot()).toBeNull();
  });

  it("reads a response's cards and refuses a malformed one", () => {
    expect(parseResponse('{"cards":["S2","S2"],"seconds":0.1}')).toEqual(["S2", "S2"]);
    expect(parseResponse('{"cards":null}')).toBeNull();
    expect(() => parseResponse('{"seconds":1}')).toThrow();
    expect(() => parseResponse(42)).toThrow();
  });
});

it("lets earlier bots answer a late final call before the human pass locks trump", async () => {
  // Seat 3 has D2, seat 2 has both S2s, seat 1 has both big jokers. The human has no call.
  const calls: number[][] = [];
  const answers = new Map([["3/0", ["D2"]], ["2/1", ["S2", "S2"]], ["1/2", ["BJ", "BJ"]]]);
  const session = await playSession(3814, 1, { startLevel: "2", throws: true, botLevel: "advanced" }, (server) => {
    const smart = smartAnswer(server);
    return standIn(async (req) => {
      if (req.kind !== "declare") return smart(req);
      if (!req.final) return null;
      const strength = [...server().rooms.values()][0].round?.declaration?.strength ?? 0;
      calls.push([req.seat, strength]);
      return answers.get(`${req.seat}/${strength}`) ?? null;
    });
  });
  expect(calls).toEqual([[1, 0], [2, 0], [3, 0], [1, 1], [2, 1], [1, 2]]);
  expect(session.frames.find((f) => f.phase === "bury")?.current_declaration).toEqual({ seat: 1, cards: ["BJ", "BJ"] });
  expect(session.ended).toBe(true);
});

it.each(["native", "inline"])("reopens a seat outside the partial reply sweep (%s)", async (mode) => {
  const rec = JSON.parse(readFileSync(join(DIR, "bridge_counter.json"), "utf8")) as GameRecord;
  const calls: number[][] = [];
  const answers = new Map([["2/0", ["D2"]], ["1/1", ["S2", "S2"]], ["3/2", ["BJ", "BJ"]]]);
  const requests: DecisionRequest[] = [];
  const spy = vi.spyOn(SmartBot.prototype, "declare").mockImplementation((view, final) => {
    if (!final) return null;
    const strength = view.declaration?.strength ?? 0;
    calls.push([view.seat, strength]);
    return answers.get(`${view.seat}/${strength}`) ?? null;
  });
  try {
    const session = await playSession(rec.seed, rec.rounds, rec.config, (server) => {
      if (mode === "inline") return null;
      const answer = smartAnswer(server);
      return standIn(async (req) => {
        requests.push(structuredClone(req));
        return answer(req);
      });
    });
    expect(calls).toEqual([[1, 0], [2, 0], [3, 1], [1, 1], [3, 2]]);
    expect(session.frames.find((f) => f.phase === "bury")?.current_declaration).toEqual({ seat: 3, cards: ["BJ", "BJ"] });
    expect(session.ended).toBe(true);
    if (mode === "native") expect(requests.map((r) => digest(roundPart(r))).join("")).toBe(rec.digests);
  } finally {
    spy.mockRestore();
  }
});

it("a final declaration answered after Leave frees the native bot for the next table", async () => {
  const clock = new VirtualClock();
  let answer!: () => void;
  const remote = standIn(async (req) => {
    if (req.final) await new Promise<void>((resolve) => { answer = resolve; });
    return null;
  });
  const server = new LocalServer({ clock, seed: () => 3814, remote });
  const socket = new LocalSocket(server);
  const start = JSON.stringify({ type: "create_room", name: "You", start: true, bot_level: "advanced" });
  socket.onopen = () => socket.send(start);
  await clock.run(() => !!answer);
  const old = remote.requests.at(-1)!;
  expect(old.final).toBe(true);
  socket.send(JSON.stringify({ type: "table_leave" }));
  await clock.run(() => !server.rooms.size);
  expect(server.rooms.size).toBe(0);
  const count = remote.requests.length;
  answer();
  await clock.run(() => true);
  expect(remote.requests).toHaveLength(count);
  expect(server.remote!.usable()).toBe(true);
  socket.send(start);
  await clock.run(() => remote.requests.length > count);
  expect(remote.requests[count].settle).toEqual([[old.token, false]]);
  expect(remote.requests[count].final).toBe(false);
});
