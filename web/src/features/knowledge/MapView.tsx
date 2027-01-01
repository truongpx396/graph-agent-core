// The pages and what connects them: a document that says something on both, or (for an editor) a contradiction between them. It opens as the whole map; a page chosen on it, or
// "What it connects to" on a page, puts that page in the middle with its neighbours, and says in words what each line is: a picture alone tells a screen reader nothing.
import { useMemo } from "react";
import type { KnowledgeLink, KnowledgePage } from "@/shared/api";
import { cx, label } from "@/shared/lib/classes";
import { around as aroundOne, drawn, HEIGHT, named, overview, type Point, short, WIDTH } from "./mapLayout";
import { count, Empty, link, Loaded } from "./parts";
import { useMap } from "./queries";
import { hashes } from "./route";

type Kind = "conflict" | "gone" | "unsourced" | "fine";
const kindOf = (page: KnowledgePage): Kind => ((page.conflicts ?? 0) > 0 ? "conflict" : (page.gone ?? 0) > 0 ? "gone" : (page.unsourced ?? 0) > 0 ? "unsourced" : "fine");
const KINDS: Record<Kind, { words: string; sign: string; dot: string }> = {
  conflict: { words: "has a contradiction to settle", sign: "!", dot: "fill-danger" },
  gone: { words: "has a line its document no longer says", sign: "?", dot: "fill-warning" },
  unsourced: { words: "has a line no document says", sign: "~", dot: "fill-ink-2" },
  fine: { words: "every line has its document", sign: "", dot: "fill-accent" },
};

/** On a phone the drawing keeps a size its names can be read at and is moved with a finger. It starts at its middle, where the chosen page is. */
const toTheMiddle = (box: HTMLElement | null) => {
  if (box) box.scrollLeft = (box.scrollWidth - box.clientWidth) / 2;
};

function Drawing({ pages, links, at, centre }: { pages: KnowledgePage[]; links: KnowledgeLink[]; at: Map<string, Point>; centre: string | null }) {
  const names = useMemo(() => named(pages, links, at), [pages, links, at]);
  return (
    <figure key={centre} ref={toTheMiddle} id="knowledgeMap" aria-label="Map of the pages" className="relative m-0 shrink-0 overflow-x-auto rounded-xl border border-line bg-surface">
      <svg viewBox={`0 0 ${WIDTH} ${HEIGHT}`} className="block max-h-[70dvh] w-full phone:max-h-none phone:w-[860px] phone:max-w-none">
      {links.map((edge) => {
        const [from, to] = [at.get(edge.a), at.get(edge.b)];
        if (!from || !to) return null;
        const conflict = (edge.conflicts ?? 0) > 0;
        return (
          <line key={`${edge.a} ${edge.b}`} x1={from.x} y1={from.y} x2={to.x} y2={to.y} className={conflict ? "stroke-danger" : "stroke-line-strong"} strokeWidth={conflict ? 2.5 : 1.2} strokeDasharray={conflict ? "7 5" : undefined} />
        );
      })}
      {pages.map((page) => {
        const point = at.get(page.id);
        if (!point) return null;
        const kind = KINDS[kindOf(page)];
        return (
          <a key={page.id} href={page.id === centre ? hashes.page(page.id) : hashes.around(page.id)} aria-label={`${page.title}: ${kind.words}`} className="map-page outline-none [&:focus-visible>circle]:stroke-ink [&:hover>circle]:stroke-ink">
            <title>{`${page.title}: ${kind.words}`}</title>
            <circle cx={point.x} cy={point.y} r={page.id === centre ? 15 : 10} strokeWidth={2.5} className={cx("stroke-transparent", kind.dot)} />
            {kind.sign && (
              <text x={point.x} y={point.y + 4.5} textAnchor="middle" className="pointer-events-none fill-accent-contrast text-[13px] font-bold">
                {kind.sign}
              </text>
            )}
            {(centre !== null || names.has(page.id)) && (
              <text x={point.x} y={point.y + (page.id === centre ? 33 : 26)} textAnchor="middle" className={cx("fill-ink text-[13px]", page.id === centre && "font-semibold")}>
                {short(page.title, page.id === centre ? 48 : 26)}
              </text>
            )}
          </a>
        );
      })}
      </svg>
    </figure>
  );
}

function Legend() {
  return (
    <ul className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-ink-2">
      {(Object.keys(KINDS) as Kind[]).map((kind) => (
        <li key={kind} className="flex items-center gap-1.5">
          <svg viewBox="0 0 20 20" className="size-4" aria-hidden="true">
            <circle cx={10} cy={10} r={9} className={KINDS[kind].dot} />
            <text x={10} y={14.5} textAnchor="middle" className="fill-accent-contrast text-[13px] font-bold">
              {KINDS[kind].sign}
            </text>
          </svg>
          {KINDS[kind].words}
        </li>
      ))}
    </ul>
  );
}

const why = (edge: KnowledgeLink) =>
  [(edge.conflicts ?? 0) > 0 && count(edge.conflicts ?? 0, "contradiction", "contradictions"), (edge.documents ?? []).length > 0 && `both in ${(edge.documents ?? []).join(", ")}`].filter(Boolean).join(" · ");

export function MapView({ around }: { around: string | null }) {
  const query = useMap();
  const { data } = query;
  const view = useMemo(() => {
    const [pages, links] = [data?.pages ?? [], data?.links ?? []];
    const centre = pages.find((page) => page.id === around) ?? null;
    if (centre) {
      const at = aroundOne(centre.id, links);
      return { centre, at, pages: pages.filter((page) => at.has(page.id)), links: links.filter(({ a, b }) => a === centre.id || b === centre.id), all: pages.length };
    }
    const chosen = drawn(pages, links);
    const at = overview(chosen.map((page) => page.id), links);
    return { centre, at, pages: chosen, links: links.filter(({ a, b }) => at.has(a) && at.has(b)), all: pages.length };
  }, [data, around]);
  const title = new Map(view.pages.map((page) => [page.id, page.title]));
  return (
    <Loaded query={query} what="the map">
      {view.all === 0 ? (
        <Empty>There is no page to show yet.</Empty>
      ) : (
        <>
          <p className="text-sm text-ink-2">
            {view.centre ? (
              <>
                What <strong className="font-semibold">{view.centre.title}</strong> connects to.{" "}
                <a className={link} href={hashes.page(view.centre.id)}>
                  Open the page
                </a>{" "}
                ·{" "}
                <a className={link} href={hashes.map}>
                  Whole map
                </a>
              </>
            ) : (
              "Two pages are joined when a document says something on both. Choose one to see what it connects to."
            )}
          </p>
          {view.pages.length < view.all && !view.centre && (
            <p className="text-xs text-muted">
              The {view.pages.length} most connected of {view.all} pages.
            </p>
          )}
          <Drawing pages={view.pages} links={view.links} at={view.at} centre={view.centre?.id ?? null} />
          {data?.can_edit && <Legend />}
          {view.centre && view.links.length === 0 && <Empty>No document says something on this page and on another one.</Empty>}
          {view.centre && view.links.length > 0 && (
            <section aria-label="Connections" className="flex flex-col gap-1.5">
              <h2 className={label}>{count(view.links.length, "connection", "connections")}</h2>
              <ul className="flex flex-col gap-1.5">
                {view.links.map((edge) => {
                  const other = edge.a === view.centre?.id ? edge.b : edge.a;
                  return (
                    <li key={other} className="map-link text-sm">
                      <a className={link} href={hashes.around(other)}>
                        {title.get(other)}
                      </a>
                      <span className="text-xs text-ink-2"> · {why(edge)}</span>
                    </li>
                  );
                })}
              </ul>
            </section>
          )}
        </>
      )}
    </Loaded>
  );
}
