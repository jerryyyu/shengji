// The nearby lobby's Bots row: the host's select, the value read-only for a
// joiner, from the room frame's bot_level (Standard when it has none).
import { describe, expect, it } from "vitest";
import type { RoomMsg } from "../protocol";
import { nearbyRoomModel } from "./nearbyModel";

const room = (you: number, extra: Partial<RoomMsg> = {}): RoomMsg => ({
  type: "room", room: "ABCD", you, host: 0, start_level: "2",
  players: [{ seat: 0, name: "Host", is_bot: false, connected: true }, { seat: 1, name: "Mei", is_bot: false, connected: true }],
  nearby: { ready: [], bots_in: null, locked: true }, ...extra,
} as RoomMsg);

describe("the nearby lobby's Bots row", () => {
  it("is the host's to pick", () => {
    const m = nearbyRoomModel(room(0, { bot_level: "advanced" }), { now: 0, botsAt: null });
    expect(m.rows?.bots).toBe("advanced");
    expect(m.rows?.opener).toBe(true);
  });

  it("is read-only for a joiner", () => {
    const m = nearbyRoomModel(room(1, { bot_level: "advanced" }), { now: 0, botsAt: null });
    expect(m.rows?.bots).toBe("advanced");
    expect(m.rows?.opener).toBe(false);
  });

  it("reads Standard from a frame that has no level", () => {
    expect(nearbyRoomModel(room(1), { now: 0, botsAt: null }).rows?.bots).toBe("standard");
  });
});

describe("the nearby lobby's seats", () => {
  it("show each person's own companion and ring", () => {
    const players = [
      { seat: 0, name: "Host", is_bot: false, connected: true, look: "bun/plain", ring: "koi" },
      { seat: 1, name: "Ann", is_bot: false, connected: true, look: "chick/yellow" },
    ];
    const [host, ann] = nearbyRoomModel({ ...room(2), players }, { now: 0, botsAt: null }).seats!;
    expect([host!.companion, host!.ring]).toEqual(["bun/plain", "koi"]);
    expect(ann!.companion).toBe("chick/yellow");
    expect(ann).not.toHaveProperty("ring");
  });
});
