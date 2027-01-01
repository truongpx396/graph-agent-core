// One knowledge page to read, as an article. What an editor does with it is behind Edit, at its own address (PageEditor.tsx): a page nobody published yet has nothing to read, and opens there.
import type { KnowledgePageDetail } from "@/shared/api";
import { button, cx } from "@/shared/lib/classes";
import { Article } from "./Article";
import { PageEditor } from "./PageEditor";
import { day, Empty, link, Loaded, needs, readers } from "./parts";
import { usePage } from "./queries";
import { Related } from "./Related";
import { hashes } from "./route";

function Reading({ detail, line, names }: { detail: KnowledgePageDetail; line: string | null; names: Record<string, string> }) {
  const { page, lines = [] } = detail;
  const open = needs(page).join(" · ");
  return (
    <>
      <header className="flex flex-col gap-1.5">
        <div className="flex items-start gap-3">
          <h2 className="min-w-0 flex-1 text-2xl font-semibold tracking-tight break-words">{page.title}</h2>
          {detail.can_edit && (
            <a href={hashes.edit(page.id)} className={cx(button, "shrink-0")}>
              Edit
            </a>
          )}
        </div>
        <p className="text-xs text-muted">
          {detail.published_at && `Published ${day(detail.published_at)} · `}
          {readers(page.domains, names)}
        </p>
        {detail.can_edit && open && (
          <p className="knowledge-needs text-xs font-medium text-ink-2">
            {open} ·{" "}
            <a className={link} href={hashes.edit(page.id)}>
              Look at it
            </a>
          </p>
        )}
      </header>
      <Article key={line} lines={lines} chosen={line} />
      <Related id={page.id} />
    </>
  );
}

export function PageView({ id, editing, line, names }: { id: string; editing: boolean; line: string | null; names: Record<string, string> }) {
  const query = usePage(id);
  const { data } = query;
  if (query.isError && !data && "status" in query.error && query.error.status === 404) return <Empty>This page does not exist, is not published, or is not yours to read.</Empty>;
  return (
    <Loaded query={query} what="the page">
      {data && <article className="knowledge-page flex flex-col gap-5">{data.can_edit && (editing || data.page.published_version == null) ? <PageEditor detail={data} names={names} /> : <Reading detail={data} line={line} names={names} />}</article>}
    </Loaded>
  );
}
