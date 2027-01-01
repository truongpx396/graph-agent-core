// A page as its editor works on it: what waits for a decision, then the page as publishing would make it, with what that adds, changes and takes off. Publish stays in sight.
import { useState } from "react";
import type { KnowledgeLine, KnowledgePageDetail } from "@/shared/api";
import { button, control, cx, label } from "@/shared/lib/classes";
import { Article } from "./Article";
import { FactList } from "./FactCard";
import { count, day, Empty, Failed, link, readers } from "./parts";
import { usePages, usePublish, useRename, useStateFact, useUnpublish } from "./queries";
import { hashes } from "./route";

const same = (a: KnowledgeLine, b: KnowledgeLine) => a.fact_id === b.fact_id && a.statement === b.statement;

function Title({ detail }: { detail: KnowledgePageDetail }) {
  const rename = useRename();
  const [title, setTitle] = useState<string | null>(null);
  const { page } = detail;
  if (title === null) {
    return (
      <div className="flex flex-wrap items-baseline gap-x-3">
        <h2 className="min-w-0 text-2xl font-semibold tracking-tight break-words">{page.title}</h2>
        {detail.can_edit && (
          <button type="button" className={cx(link, "text-xs")} onClick={() => setTitle(page.title)}>
            Rename
          </button>
        )}
      </div>
    );
  }
  return (
    <form
      className="flex flex-wrap items-center gap-2"
      onSubmit={(event) => {
        event.preventDefault();
        rename.mutate({ id: page.id, title: title.trim() }, { onSuccess: () => setTitle(null) });
      }}
    >
      <input className={cx(control, "min-w-0 flex-1")} aria-label="Page title" maxLength={80} value={title} onChange={(event) => setTitle(event.target.value)} />
      <button type="submit" className={button} disabled={rename.isPending || title.trim() === ""}>
        Save
      </button>
      <button type="button" className={button} onClick={() => setTitle(null)}>
        Cancel
      </button>
      <Failed error={rename.error} doing="rename the page" />
    </form>
  );
}

function StateALine({ pageId }: { pageId: string }) {
  const state = useStateFact();
  const [words, setWords] = useState("");
  return (
    <form
      className="flex flex-col gap-1.5"
      onSubmit={(event) => {
        event.preventDefault();
        state.mutate({ id: pageId, statement: words.trim() }, { onSuccess: () => setWords("") });
      }}
    >
      <label className="flex flex-col gap-1">
        <span className={label}>Add a line no document holds (it carries your name)</span>
        <input className={control} maxLength={300} value={words} onChange={(event) => setWords(event.target.value)} />
      </label>
      <button type="submit" className={cx(button, "self-start")} disabled={state.isPending || words.trim() === ""}>
        Add
      </button>
      <Failed error={state.error} doing="add the line" />
    </form>
  );
}

export function PageEditor({ detail, names }: { detail: KnowledgePageDetail; names: Record<string, string> }) {
  const publish = usePublish();
  const unpublish = useUnpublish();
  const pages = usePages(true);
  const { page, lines = [], facts = [], versions = [] } = detail;
  const next = detail.draft ?? [];
  const isPublished = page.published_version != null;
  const differs = page.unpublished_changes || !isPublished;
  const marks = new Map(isPublished ? next.filter((line) => !lines.some((old) => same(old, line))).map((line) => [line.fact_id, lines.some((old) => old.fact_id === line.fact_id) ? "Changed" : "New"]) : []);
  const removed = lines.filter((line) => !next.some((now) => now.fact_id === line.fact_id));
  return (
    <>
      <div className="sticky top-0 z-10 -mt-2 flex flex-wrap items-center gap-2 border-b border-line bg-page py-2">
        <span className="min-w-0 flex-1 text-xs text-ink-2">{!isPublished ? "Nobody can read this yet" : differs ? "Changes not published" : "Published as it stands"}</span>
        {isPublished && (
          <a href={hashes.page(page.id)} className={button}>
            Done
          </a>
        )}
        {differs && next.length > 0 && (
          <button
            type="button"
            className="cursor-pointer rounded-lg bg-accent px-3 py-1.5 text-sm font-semibold text-accent-contrast enabled:hover:bg-accent-hover focus-visible:outline-2 focus-visible:outline-accent disabled:opacity-50"
            disabled={publish.isPending}
            onClick={() => publish.mutate({ id: page.id, expected: page.published_version ?? null })}
          >
            {publish.isPending ? "Publishing…" : "Publish"}
          </button>
        )}
      </div>
      <Failed error={publish.error} doing="publish it" />
      <header className="flex flex-col gap-1">
        <Title detail={detail} />
        {page.question && page.question !== page.title && <p className="text-sm text-ink-2">Started from the question “{page.question}”</p>}
        <p className="text-xs text-muted">{readers(page.domains, names)}</p>
      </header>
      {facts.length > 0 && (
        <section aria-label="To review" className="flex flex-col gap-2">
          <h3 className={label}>{count(facts.length, "line", "lines")} to review</h3>
          <FactList facts={facts} pages={pages.data?.pages ?? []} />
        </section>
      )}
      <section aria-label={differs ? "What would be published" : "The page"} className="flex flex-col gap-4">
        {differs && next.length > 0 && <h3 className={label}>{isPublished ? "The page after you publish" : "What would be published"}</h3>}
        {next.length > 0 ? <Article lines={next} marks={marks} /> : <Empty>{facts.length > 0 ? "Accept a line to put it on the page." : "Nothing on this page yet. Upload a document about it, or add a line below."}</Empty>}
        {removed.map((line) => (
          <p key={line.fact_id} className="text-sm text-ink-2">
            Taken off: <s>{line.statement}</s>
          </p>
        ))}
      </section>
      <StateALine pageId={page.id} />
      {versions.length > 0 && (
        <details className="text-xs text-ink-2">
          <summary className="cursor-pointer text-muted">History</summary>
          <ul className="mt-1.5 flex flex-col gap-1">
            {versions.map((version) => (
              <li key={version.version}>
                Version {version.version} · {day(version.published_at)} · {version.published_by === "system" ? "automatically" : `by ${version.published_by}`}
                {version.reason && ` · ${version.reason}`}
              </li>
            ))}
          </ul>
        </details>
      )}
      {isPublished && (
        <div className="flex flex-col items-start gap-1.5 border-t border-line pt-3">
          <button type="button" className={button} disabled={unpublish.isPending} title="The assistants and the readers no longer have it. Its lines stay here" onClick={() => unpublish.mutate(page.id)}>
            Take it away from readers
          </button>
          <Failed error={unpublish.error} doing="take it away" />
        </div>
      )}
    </>
  );
}
