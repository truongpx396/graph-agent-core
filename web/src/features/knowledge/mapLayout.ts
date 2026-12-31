import type { KnowledgeLink, KnowledgePage } from "@/shared/api";

// Where each page stands on the map. Worked out here rather than by a library: a few hundred points, the same picture each time (nothing is random), and no new script to trust.
export const WIDTH = 900;
export const HEIGHT = 560;
const MARGIN_X = 90;
const MARGIN_Y = 36;
/** More than this is a blot, not a map, and slows the browser: then the most connected ones are drawn, and the page says so. */
export const MOST = 120;
const ROUNDS = 160;
/** How far apart two pages stand where there is room for it: a circle and a name. */
const ROOM = 64;

export interface Point {
  x: number;
  y: number;
}
type Link = Pick<KnowledgeLink, "a" | "b">;

export const degrees = (links: readonly Link[]): Map<string, number> => {
  const count = new Map<string, number>();
  for (const { a, b } of links) for (const id of [a, b]) count.set(id, (count.get(id) ?? 0) + 1);
  return count;
};

export const short = (title: string, most = 26) => (title.length > most ? `${title.slice(0, most - 1)}…` : title);

/** Which pages carry their name on the whole map: the most connected first, and only where the name covers no other name and no other page. The rest say it when pointed at. */
export function named(pages: readonly KnowledgePage[], links: readonly Link[], at: ReadonlyMap<string, Point>): Set<string> {
  const count = degrees(links);
  const boxes: { left: number; right: number; top: number; bottom: number }[] = [];
  const dots = [...at];
  const chosen = new Set<string>();
  for (const page of pages.toSorted((one, two) => (count.get(two.id) ?? 0) - (count.get(one.id) ?? 0))) {
    const point = at.get(page.id);
    if (!point) continue;
    const half = short(page.title).length * 3.6 + 3; // half the width of 13px text, about
    const box = { left: point.x - half, right: point.x + half, top: point.y + 13, bottom: point.y + 31 };
    const hits = boxes.some((other) => box.left < other.right && other.left < box.right && box.top < other.bottom && other.top < box.bottom);
    const covers = dots.some(([id, dot]) => id !== page.id && dot.x > box.left - 10 && dot.x < box.right + 10 && dot.y > box.top - 10 && dot.y < box.bottom + 10);
    if (hits || covers) continue;
    boxes.push(box);
    chosen.add(page.id);
  }
  return chosen;
}

/** The pages to draw: every one, or the most connected of too many. */
export function drawn(pages: readonly KnowledgePage[], links: readonly Link[]): KnowledgePage[] {
  if (pages.length <= MOST) return [...pages];
  const count = degrees(links);
  return pages.toSorted((one, two) => (count.get(two.id) ?? 0) - (count.get(one.id) ?? 0)).slice(0, MOST);
}

/** One page and what it touches: the page in the middle, the others around it. */
export function around(id: string, links: readonly Link[]): Map<string, Point> {
  const near = links.filter(({ a, b }) => a === id || b === id).map(({ a, b }) => (a === id ? b : a));
  const at = new Map([[id, { x: WIDTH / 2, y: HEIGHT / 2 }]]);
  near.forEach((other, i) => {
    const angle = (2 * Math.PI * i) / near.length - Math.PI / 2;
    // Past a dozen they stand on two rings, so their names do not run into each other.
    const reach = near.length > 12 && i % 2 === 1 ? 0.62 : 1;
    at.set(other, { x: WIDTH / 2 + Math.cos(angle) * reach * (WIDTH / 2 - MARGIN_X), y: HEIGHT / 2 + Math.sin(angle) * reach * (HEIGHT / 2 - MARGIN_Y) });
  });
  return at;
}

/** Stretches these positions over `size`, leaving a margin for the names. */
const fit = (values: number[], size: number, margin: number) => {
  const [low, high] = [Math.min(...values), Math.max(...values)];
  return (value: number) => (high - low < 1e-6 ? size / 2 : margin + ((value - low) / (high - low)) * (size - 2 * margin));
};

/** Moves apart what landed nearly on one spot, so each page can be pressed and its name read. */
function spread(ids: readonly string[], points: Point[]): Map<string, Point> {
  const gap = Math.min(ROOM, Math.sqrt((WIDTH * HEIGHT) / (points.length * 2.5)));
  for (let round = 0; round < 60; round++) {
    points.forEach((p, i) =>
      points.slice(i + 1).forEach((q) => {
        const [dx, dy] = [p.x - q.x || 0.1, p.y - q.y || 0.1];
        const distance = Math.hypot(dx, dy);
        if (distance >= gap) return;
        const by = (gap - distance) / distance / 2;
        p.x += dx * by;
        p.y += dy * by;
        q.x -= dx * by;
        q.y -= dy * by;
      }),
    );
    for (const point of points) {
      point.x = Math.min(Math.max(point.x, MARGIN_X), WIDTH - MARGIN_X);
      point.y = Math.min(Math.max(point.y, MARGIN_Y), HEIGHT - MARGIN_Y);
    }
  }
  return new Map(ids.map((id, i) => [id, points[i] ?? { x: WIDTH / 2, y: HEIGHT / 2 }]));
}

/** All of them: linked pages pull each other together, every two push each other apart (Fruchterman and Reingold), from a circle and cooling down. */
export function overview(ids: readonly string[], links: readonly Link[]): Map<string, Point> {
  const points = ids.map((_, i) => ({ x: Math.cos((2 * Math.PI * i) / ids.length), y: Math.sin((2 * Math.PI * i) / ids.length) }));
  const index = new Map(ids.map((id, i) => [id, i]));
  const pairs = links.flatMap(({ a, b }) => {
    const [i, j] = [index.get(a), index.get(b)];
    return i === undefined || j === undefined ? [] : [[i, j] as const];
  });
  const apart = 1.6 / Math.sqrt(Math.max(ids.length, 1));
  for (let round = 0; round < ROUNDS; round++) {
    const moves = points.map(({ x, y }) => ({ x: -x * 0.02, y: -y * 0.02 })); // a little toward the middle, so a page with no link stays in the picture
    const push = (i: number, j: number, by: (distance: number) => number) => {
      const [p, q, mp, mq] = [points[i], points[j], moves[i], moves[j]];
      if (!p || !q || !mp || !mq) return;
      const [dx, dy] = [p.x - q.x, p.y - q.y];
      const distance = Math.max(Math.hypot(dx, dy), 0.01);
      const force = by(distance) / distance;
      mp.x += dx * force;
      mp.y += dy * force;
      mq.x -= dx * force;
      mq.y -= dy * force;
    };
    for (let i = 0; i < points.length; i++) for (let j = i + 1; j < points.length; j++) push(i, j, (distance) => (apart * apart) / distance);
    for (const [i, j] of pairs) push(i, j, (distance) => -(distance * distance) / apart);
    const step = 0.15 * (1 - round / ROUNDS);
    points.forEach((point, i) => {
      const move = moves[i] ?? { x: 0, y: 0 };
      const length = Math.max(Math.hypot(move.x, move.y), 1e-9);
      point.x += (move.x / length) * Math.min(length, step);
      point.y += (move.y / length) * Math.min(length, step);
    });
  }
  const [fitX, fitY] = [fit(points.map((p) => p.x), WIDTH, MARGIN_X), fit(points.map((p) => p.y), HEIGHT, MARGIN_Y)];
  return spread(ids, points.map(({ x, y }) => ({ x: fitX(x), y: fitY(y) })));
}
