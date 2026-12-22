import { describe, expect, it } from "vitest";
import { springFestival } from "./festival";

const at = (day: string, by = 0) => { const t = new Date(`${day}T12:00:00`); t.setDate(t.getDate() + by); return t; };

describe("Spring Festival", () => {
  it.each([["2027-02-05", "2027-02-20"], ["2028-01-25", "2028-02-09"], ["2029-02-12", "2029-02-27"]])("runs from the eve, %s, to the Lantern Festival, %s", (eve, last) => {
    expect([at(eve, -1), at(eve), at(eve, 1), at(last), at(last, 1)].map((d) => springFestival(d))).toEqual([false, true, true, true, false]);
  });

  it("lights the whole of its first and last days, by the device's own clock", () => {
    expect([new Date(2027, 1, 4, 23, 59), new Date(2027, 1, 5), new Date(2027, 1, 20, 23, 59), new Date(2027, 1, 21)].map((d) => springFestival(d)))
      .toEqual([false, true, true, false]);
  });

  it("agrees with the browser's Chinese calendar in every listed year but the two it has a day off", () => {
    const lunar = new Intl.DateTimeFormat("en-u-ca-chinese", { month: "numeric", day: "numeric" });
    for (const y of [2028, 2029, 2031, 2032, 2033, 2034, 2035, 2036]) {
      const on = Array.from({ length: 90 }, (_, n) => new Date(y, 0, 1 + n, 12)).filter((d) => springFestival(d));
      const dates = on.map((d) => lunar.formatToParts(d)).map((p) => ["month", "day"].map((type) => p.find((x) => x.type === type)?.value).join("/"));
      expect([y, on.length, dates[1], dates[15]]).toEqual([y, 16, "1/1", "1/15"]);
    }
  });
});
