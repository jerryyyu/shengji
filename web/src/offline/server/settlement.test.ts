// @vitest-environment node
import { expect, it } from "vitest";
import { BotGate, DECISION_LIMIT, type DecisionRequest } from "./pybot";
import { VirtualClock } from "./clock";

for (const failure of ["reject", "throw", "late-reject"] as const) {
  it(`preserves accepted verdicts across ${failure}`, async () => {
    const clock = new VirtualClock();
    const requests: DecisionRequest[] = [];
    let reject!: (error: Error) => void;
    const gate = new BotGate({ ready: () => true, decide: req => {
      requests.push(req);
      if (requests.length !== 2) return Promise.resolve(null);
      if (failure === "throw") throw new Error("transport unavailable");
      if (failure === "reject") return Promise.reject(new Error("transport unavailable"));
      return new Promise((_, no) => { reject = no; });
    } }, clock);
    const req: DecisionRequest = { v: 1, kind: "declare", seat: 1, deck: [], trump_rank: "2", banker: null, log: [] };
    const first = await gate.ask(req);
    expect(first.ok).toBe(true);
    if (!first.ok) throw new Error("first decision unavailable");
    gate.commit(first.token);
    const second = gate.ask(req);
    if (failure === "late-reject") {
      await clock.run(() => gate.stats.timeout > 0);
      expect(gate.usable()).toBe(false);
      reject(new Error("transport unavailable"));
      await Promise.resolve();
    }
    expect((await second).ok).toBe(false);
    await gate.ask(req);
    expect(requests[2].settle).toEqual([[first.token, true], [requests[1].token, false]]);
    // Delivery succeeded: the prior batch must not accumulate indefinitely.
    await gate.ask(req);
    expect(requests[3].settle).toEqual([]);
  });
}

for (const kind of ["declare", "bury", "play"] as const) {
  it(`rejects a late ${kind} reply even when the timer is still queued`, async () => {
    let now = 0;
    const timers: (() => void)[] = [];
    const requests: DecisionRequest[] = [];
    const gate = new BotGate({ ready: () => true, decide: req => {
      requests.push(req);
      return Promise.resolve(["S2"]);
    } }, { now: () => now, setTimeout: fn => timers.push(fn) });
    const req: DecisionRequest = { v: 1, kind, seat: 1, deck: [], trump_rank: "2", banker: null, log: [] };
    const answer = gate.ask(req);
    now = DECISION_LIMIT[kind] + 0.25;
    expect(await answer).toEqual({ ok: false, reason: "timeout", seconds: now });
    expect(gate.usable()).toBe(true);
    const next = await gate.ask(req);
    expect(next.ok).toBe(true);
    expect(requests[1].settle).toEqual([[requests[0].token, false]]);
    for (const fire of timers) fire();
    expect(gate.stats.timeout).toBe(1);
    expect(gate.stats.answered).toBe(1);
    expect(gate.unsent()).toEqual([]);
  });
}

it("includes synchronous bridge work in the play budget", async () => {
  let now = 0;
  let remaining = 0;
  let fire!: () => void;
  const gate = new BotGate({ ready: () => true, decide: () => {
    now += 0.5;
    return new Promise(() => {});
  } }, { now: () => now, setTimeout: (fn, delay) => { fire = fn; remaining = delay; } });
  const answer = gate.ask({ v: 1, kind: "play", seat: 1, deck: [], trump_rank: "2", banker: null, log: [] });
  expect(remaining).toBe(DECISION_LIMIT.play - 0.5);
  now += remaining;
  fire();
  expect(await answer).toEqual({ ok: false, reason: "timeout", seconds: DECISION_LIMIT.play });
  expect(gate.usable()).toBe(false);
});
