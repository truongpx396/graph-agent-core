// Where else to read, at the foot of a page: the pages that name this one, then those a document says something on too.
import { cx, label } from "@/shared/lib/classes";
import { count, link } from "./parts";
import { useRelated } from "./queries";
import { hashes } from "./route";

export function Related({ id }: { id: string }) {
  const pages = useRelated(id).data?.pages ?? [];
  if (pages.length === 0) return null; // also while it loads or when it could not: the page is whole without it
  return (
    <section aria-label="Related pages" className="knowledge-related border-t border-line pt-3">
      <h3 className={label}>Related pages</h3>
      <ul className="mt-1 flex flex-col gap-0.5 text-sm">
        {pages.map((page) => (
          <li key={page.page_id} className="break-words">
            <a className={link} href={hashes.page(page.page_id)}>
              {page.title}
            </a>
            <span className="text-xs text-muted">
              {[page.names_this && "names this page", (page.conflicts ?? 0) > 0 && count(page.conflicts ?? 0, "contradiction", "contradictions"), (page.documents ?? []).length > 0 && `both in ${(page.documents ?? []).join(", ")}`]
                .filter(Boolean)
                .map((why) => ` · ${why}`)}
            </span>
          </li>
        ))}
      </ul>
      <a className={cx(link, "mt-1.5 inline-block text-xs")} href={hashes.around(id)}>
        See them on the map
      </a>
    </section>
  );
}
