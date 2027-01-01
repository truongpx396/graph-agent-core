// What the search box finds beside the titles: the lines of pages that have the words. Each opens its page at that line.
import { cx, label } from "@/shared/lib/classes";
import { link } from "./parts";
import { useSearch } from "./queries";
import { hashes } from "./route";

export function Found({ typed, className }: { typed: string; className?: string }) {
  const { enabled, query, settled } = useSearch(typed);
  if (!enabled) return null;
  const hits = query.data?.hits ?? [];
  return (
    <section aria-label="In the text" className={cx("knowledge-found-text flex flex-col gap-2", className)}>
      <h2 className={label}>In the text</h2>
      {query.isError && (
        <p className="text-xs text-ink-2">
          Couldn't search the pages ·{" "}
          <button type="button" className={link} onClick={() => void query.refetch()}>
            Retry
          </button>
        </p>
      )}
      {!query.isError && hits.length === 0 && <p className="text-xs text-muted">{settled && query.data ? "No line has these words." : "Searching…"}</p>}
      {hits.map((hit) => (
        <div key={hit.page_id} className="knowledge-hit">
          <a href={hashes.page(hit.page_id)} className={cx(link, "text-sm break-words")}>
            {hit.title}
          </a>
          <ul>
            {hit.lines.map((line) => (
              <li key={line.fact_id}>
                <a href={hashes.page(hit.page_id, line.fact_id)} className="block rounded-md py-1 text-xs break-words text-ink-2 hover:bg-surface-hover focus-visible:outline-2 focus-visible:outline-accent phone:py-3.5">
                  {line.statement}
                </a>
              </li>
            ))}
          </ul>
          {(hit.more ?? 0) > 0 && <p className="text-xs text-muted">and {hit.more} more</p>}
        </div>
      ))}
    </section>
  );
}
