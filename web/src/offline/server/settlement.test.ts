// @vitest-environment node
import { expect, it, vi } from "vitest";
import { BotGate, type DecisionRequest } from "./pybot";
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

it("keeps verdicts distinct when the page reloads into a different bot level", async () => {
  const sent: DecisionRequest[] = [];
  const remote = { ready: () => true, decide: async (request: DecisionRequest) => {
    sent.push(request);
    return null;
  } };
  const req: DecisionRequest = { v: 1, kind: "declare", seat: 1, deck: [], trump_rank: "2", banker: null, log: [["deal", 4]] };
  // The native interpreter still holds a copy whose verdict left with the old page.
  const before = new BotGate(remote, new VirtualClock());
  const old = await before.ask({ ...req, level: "advanced" });
  if (!old.ok) throw new Error("missing advanced decision");
  before.commit(old.token);

  vi.resetModules();
  const { BotGate: FreshGate } = await import("./pybot");
  const after = new FreshGate(remote, new VirtualClock());
  const live = await after.ask({ ...req, level: "standard" });
  if (!live.ok) throw new Error("missing standard decision");
  after.commit(live.token);
  await after.ask({ ...req, level: "standard", seat: 2 });
  expect(sent[1].settle).toEqual([]);
  expect(sent[2].settle).toEqual([[live.token, true]]);
  expect(live.token).not.toBe(old.token);
});
