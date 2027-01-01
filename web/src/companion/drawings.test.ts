// What the drawings themselves promise: an outline of down is one closed
// line (two halves meeting down the middle show a hairline over a face), a
// figure stands on a contact shadow, the table's colour reaches its shaded
// edge, and the Little Dragon is lit as its drawing is, not by the table.
import { describe, expect, it } from "vitest";
import { DRAWINGS } from "./kinds";
import type { DrawnKind } from "./kinds";
import { fluff } from "./rig";
import { parseArt } from "./Tractor";
import type { ArtNode } from "./Tractor";

const KINDS = Object.keys(DRAWINGS) as DrawnKind[];
const flat = (nodes: ArtNode[]): ArtNode[] => nodes.flatMap((node) => [node, ...flat(node[2])]);
const shapes = (kind: DrawnKind) => flat(parseArt(DRAWINGS[kind].markup("" as never, "t", { pose: "idle", still: true })));
const outline = (kind: DrawnKind, paint: string) => shapes(kind).filter(([tag, a]) => tag === "path" && a.fill === `url(#${paint}-t)`).map(([, a]) => a.d);

describe("an outline of down", () => {
  it.each([["chick", "down", 7], ["sparrow", "belly", 6]] as const)("the %s's is one closed line with tufts down both sides and no straight edge", (kind, paint, tufts) => {
    const [d, ...rest] = outline(kind, paint);
    expect(rest).toEqual([]);
    expect(d.match(/M/gi)).toHaveLength(1);
    expect(d.match(/Z/gi)).toHaveLength(1);
    expect(d.endsWith("Z")).toBe(true);
    expect(d).not.toMatch(/[LHV]/i);
    expect(d.match(/C/g)!.length).toBeGreaterThanOrEqual(2 * tufts);
  });

  it("goes down one side and back up the other: it passes the middle only at the crown and the foot", () => {
    const d = fluff({ cx: 190, cy: 236, rx: 108, up: 128, down: 106, tufts: 7, amp: 6 });
    const ends = [...d.matchAll(/(?:M|Q\S+ \S+ |C\S+ \S+ \S+ \S+ )(\S+?) (-?[\d.]+)(?=[A-Z])/g)].map((m) => Number(m[1]));
    const sides = ends.map((x) => Math.sign(Math.round(x - 190))).filter((s) => s !== 0);
    expect(sides.filter((s, i) => i > 0 && s !== sides[i - 1])).toHaveLength(1);
  });
});

describe("every figure", () => {
  it.each(KINDS)("the %s stands on a soft shadow with a darker contact inside it", (kind) => {
    const shade = shapes(kind).find(([, a]) => a.class === "cmp-shadow")!;
    const [soft, contact] = shade[2].map(([, a]) => ({ rx: Number(a.rx), cx: a.cx, fill: a.fill }));
    expect([soft.fill, contact.fill]).toEqual(["url(#shadow-t)", "url(#contact-t)"]);
    expect(contact.rx).toBeLessThan(soft.rx);
    expect(contact.cx).toBe(soft.cx);
  });

  it.each(KINDS)("the %s's ids are each defined once, and each paint it uses is defined", (kind) => {
    const all = shapes(kind);
    const ids = all.map(([, a]) => a.id).filter(Boolean);
    expect(new Set(ids).size).toBe(ids.length);
    const used = all.flatMap(([, a]) => [a.fill, a.stroke, a["clip-path"]]).flatMap((v) => /^url\(#(.+)\)$/.exec(v ?? "")?.[1] ?? []);
    expect(used.filter((id) => !ids.includes(id))).toEqual([]);
  });

  it.each(KINDS)("the %s takes the table's colour on its shaded edge, the Dragon excepted", (kind) => {
    const all = shapes(kind);
    const lit = new Set(all.filter(([, a, kids]) => a.id && kids.some(([, s]) => s["stop-color"]?.includes("--cmp-bounce"))).map(([, a]) => `url(#${a.id})`));
    const uses = all.some(([, a]) => lit.has(a.fill) || lit.has(a.stroke));
    expect(uses).toBe(kind !== "dragon");
  });
});

it("the Bun sits in a basket whose back rim closes behind it: no table shows between the bun and the steamer", () => {
  const rim = shapes("bun").find(([tag, a]) => tag === "ellipse" && a.cy === "268")![1];
  // the bun's foot is at 286 and the front of the steamer starts at 292 in the middle
  expect(Number(rim.cy) + Number(rim.ry)).toBeGreaterThanOrEqual(292);
});
