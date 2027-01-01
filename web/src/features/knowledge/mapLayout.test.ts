import { describe, expect, it } from "vitest";
import { around, drawn, HEIGHT, MOST, named, overview, type Point, WIDTH } from "./mapLayout";

const ids = Array.from({ length: 30 }, (_, i) => `p${i}`);
const links = [...ids.slice(1, 6).map((b) => ({ a: "p0", b })), ...ids.slice(11, 16).map((b) => ({ a: "p10", b }))];
const inside = (points: Iterable<Point>) => [...points].every(({ x, y }) => x >= 0 && x <= WIDTH && y >= 0 && y <= HEIGHT);
const apart = (at: Map<string, Point>, a: string, b: string) => Math.hypot((at.get(a)?.x ?? 0) - (at.get(b)?.x ?? 0), (at.get(a)?.y ?? 0) - (at.get(b)?.y ?? 0));

describe("where the pages stand on the map", () => {
  it("draws the same picture each time, all of it inside, with no two pages on one spot", () => {
    const at = overview(ids, links);
    expect([...at]).toEqual([...overview(ids, links)]);
    expect(inside(at.values())).toBe(true);
    const closest = Math.min(...ids.flatMap((a, i) => ids.slice(i + 1).map((b) => apart(at, a, b))));
    expect(closest).toBeGreaterThan(40);
  });

  it("keeps a full map's pages apart enough to press", () => {
    const full = Array.from({ length: MOST }, (_, i) => `n${i}`);
    const at = overview(full, full.slice(1).map((b) => ({ a: "n0", b })));
    expect(Math.min(...full.flatMap((a, i) => full.slice(i + 1).map((b) => apart(at, a, b))))).toBeGreaterThan(20);
    expect(inside(at.values())).toBe(true);
  });

  it("puts linked pages nearer than unlinked ones", () => {
    const at = overview(ids, links);
    const mean = (pairs: { a: string; b: string }[]) => pairs.reduce((sum, { a, b }) => sum + apart(at, a, b), 0) / pairs.length;
    expect(mean(links)).toBeLessThan(mean(ids.flatMap((a, i) => ids.slice(i + 1).map((b) => ({ a, b })))) / 1.5);
  });

  it("puts one page in the middle with only what it touches around it", () => {
    const at = around("p0", links);
    expect([...at.keys()].toSorted()).toEqual(["p0", "p1", "p2", "p3", "p4", "p5"]);
    expect(at.get("p0")).toEqual({ x: WIDTH / 2, y: HEIGHT / 2 });
    expect(inside(at.values())).toBe(true);
    expect([...around("alone", links).keys()]).toEqual(["alone"]);
  });

  it("writes no name over another name or another page, and gives the most connected its name first", () => {
    const pages = ["hub", "beside", "below", "far"].map((id) => ({ id, title: `The page called ${id}` }) as never);
    const at = new Map([["beside", { x: 330, y: 100 }], ["hub", { x: 300, y: 100 }], ["below", { x: 300, y: 300 }], ["far", { x: 700, y: 300 }]]);
    expect([...named(pages, [{ a: "hub", b: "far" }], at)].toSorted()).toEqual(["below", "far", "hub"]);
    expect([...named(pages, [], new Map([["below", { x: 300, y: 80 }], ["hub", { x: 300, y: 100 }]]))]).toEqual(["hub"]);
  });

  it("draws one page, and the most connected of too many", () => {
    expect(inside(overview(["only"], []).values())).toBe(true);
    const many = Array.from({ length: MOST + 50 }, (_, i) => ({ id: `n${i}`, title: `n${i}` }) as never);
    const shown = drawn(many, [{ a: `n${MOST + 40}`, b: `n${MOST + 41}` }]);
    expect(shown).toHaveLength(MOST);
    expect(shown.slice(0, 2).map((page) => page.id)).toEqual([`n${MOST + 40}`, `n${MOST + 41}`]);
  });
});
