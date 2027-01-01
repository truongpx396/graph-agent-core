import { button, cx } from "@/shared/lib/classes";
import { hasWords } from "@/shared/lib/hasWords";
import { Found } from "./Found";
import { day, Empty, Failed, link, Loaded, needs, readers } from "./parts";
import { usePages, useSavePages } from "./queries";
import { hashes } from "./route";
import { Search } from "./Side";

/** Every page this person may read. An editor also sees what each still needs, the ones that need something first. */
export function PagesList({ names, query: typed, onSearch }: { names: Record<string, string>; query: string; onSearch: (query: string) => void }) {
  const query = usePages(true);
  const save = useSavePages();
  const { data } = query;
  const all = data?.pages ?? [];
  const pages = all.filter((page) => hasWords(page.title, typed.trim())).toSorted((a, b) => Number(needs(b).length > 0) - Number(needs(a).length > 0));
  const published = all.some((page) => page.published_version);
  return (
    <Loaded query={query} what="the pages">
      <div className="flex flex-wrap items-center gap-2">
        <p className="min-w-60 flex-1 text-sm text-ink-2">What your documents say, by topic, with the words each line comes from. The assistants answer from the published pages too.</p>
        {published && (
          <button type="button" className={button} disabled={save.isPending} title="Every page you can read, as Markdown files in a zip" onClick={() => save.mutate(undefined)}>
            {save.isPending ? "Exporting…" : "Export"}
          </button>
        )}
        {data?.can_edit && (
          <a href={hashes.new} className={cx(button, "font-semibold")}>
            Start a page
          </a>
        )}
      </div>
      <Failed error={save.error} doing="export the pages" />
      {all.length > 0 && <Search query={typed} onSearch={onSearch} className="desk:hidden" />}
      {all.length > 0 && pages.length === 0 && <Empty>No page has “{typed.trim()}” in its title.</Empty>}
      {all.length === 0 && <Empty>{data?.can_edit ? "No pages yet. Upload a document: what it says comes to the review, and accepted lines make the pages." : "Nothing is published yet."}</Empty>}
      <ul className="flex flex-col divide-y divide-line">
        {pages.map((page) => (
          <li key={page.id} className="knowledge-item flex flex-col gap-0.5 py-3">
            <div className="flex items-baseline gap-2">
              <a href={hashes.page(page.id)} className={cx(link, "min-w-0 text-base break-words")}>
                {page.title}
              </a>
              {data?.can_edit && !page.published_version && <span className="shrink-0 rounded-full border border-line px-1.5 text-xs text-muted">Not published</span>}
            </div>
            <p className="text-xs text-muted">
              {readers(page.domains, names)}
              {page.updated_at && ` · changed ${day(page.updated_at)}`}
            </p>
            {needs(page).length > 0 && <p className="knowledge-needs text-xs font-medium text-ink-2">{needs(page).join(" · ")}</p>}
          </li>
        ))}
      </ul>
      <Found typed={typed} className="desk:hidden" />
    </Loaded>
  );
}
