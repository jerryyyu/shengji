// The one line under Play: it names the people a tap can watch, in the mode
// the tap opens, else a replay, else nothing.
import { afterEach, describe, expect, it } from "vitest";
import { setLanguageChoice } from "../i18n";
import { watchLine } from "../queue/watchLine";

const base = { tables: 0, playing: 0, waiting: 0, ranked: 0, casual: 0, watch: 1, rerun: true };

afterEach(() => setLanguageChoice("system"));

describe("the line under Play", () => {
  it("counts the chosen mode's people and opens that mode", () => {
    const p = { ...base, playing_ranked: 3, playing_casual: 2 };
    expect(watchLine(p, "ranked")).toEqual({ text: "3 playing ranked", mode: "ranked", live: true });
    expect(watchLine(p, "casual")).toEqual({ text: "2 playing casual", mode: "casual", live: true });
  });

  it("names the other mode when only it has people", () => {
    expect(watchLine({ ...base, playing_ranked: 0, playing_casual: 3 }, "ranked"))
      .toEqual({ text: "3 playing casual", mode: "casual", live: true });
    expect(watchLine({ ...base, playing_ranked: 1, playing_casual: 0 }, "casual"))
      .toEqual({ text: "1 playing ranked", mode: "ranked", live: true });
  });

  it("reads Watch a replay with nobody to watch, whatever the open tables and the queue hold", () => {
    const replay = { text: "Watch a replay", mode: "ranked", live: false };
    expect(watchLine({ ...base, watch: 0, playing_ranked: 0, playing_casual: 0 }, "ranked")).toEqual(replay);
    expect(watchLine({ ...base, watch: 0, tables: 2, playing: 4, waiting: 3, ranked: 2 }, "ranked")).toEqual(replay);
  });

  it("never puts the old one-number count under a mode's name", () => {
    expect(watchLine({ ...base, tables: 1, playing: 5, ranked: 1 }, "ranked")?.text).toBe("Watch a replay");
  });

  it("says nothing with nothing to watch, or before the server's first counts", () => {
    expect(watchLine(null, "ranked")).toBeNull();
    expect(watchLine({ ...base, watch: 0, rerun: false }, "ranked")).toBeNull();
    expect(watchLine({ tables: 1, playing: 2, waiting: 0, ranked: 1 }, "ranked")).toBeNull();
  });

  it("says it in both Chinese scripts", () => {
    const p = { ...base, playing_ranked: 3, playing_casual: 3 };
    const all = () => [watchLine(p, "ranked")?.text, watchLine(p, "casual")?.text, watchLine(base, "ranked")?.text];
    setLanguageChoice("zh-Hans");
    expect(all()).toEqual(["排位 3 人在玩", "休闲 3 人在玩", "看回放"]);
    setLanguageChoice("zh-Hant");
    expect(all()).toEqual(["排位 3 人在玩", "休閒 3 人在玩", "看回放"]);
  });
});
