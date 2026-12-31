import { button, cx } from "@/shared/lib/classes";
import { card, day, Empty, Failed, link, Loaded, needs, readers } from "./parts";
import { usePages, useSavePages } from "./queries";
import { hashes } from "./route";

/** Every page this person may read. An editor also sees what each still needs, the ones that need something first. */
export function PagesList({ names }: { names: Record<string, string> }) {
  const query = usePages(true);
  const save = useSavePages();
  const { data } = query;
  const pages = (data?.pages ?? []).toSorted((a, b) => Number(needs(b).length > 0) - Number(needs(a).length > 0));
  const published = pages.some((page) => page.published_version);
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
      {pages.length === 0 && <Empty>{data?.can_edit ? "No pages yet. Upload a document: what it says comes to the review, and accepted lines make the pages." : "Nothing is published yet."}</Empty>}
      <ul className="flex flex-col gap-2">
        {pages.map((page) => (
          <li key={page.id} className={cx("knowledge-item flex flex-col gap-1", card)}>
            <div className="flex items-baseline gap-2">
              <a href={hashes.page(page.id)} className={cx(link, "min-w-0 text-sm break-words")}>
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
    </Loaded>
  );
}
