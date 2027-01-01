// One knowledge page: for a reader, its lines and where each is written; for an editor also what publishing now would change, what waits for a decision, and its history.
import { useState } from "react";
import type { KnowledgeLine, KnowledgePageDetail } from "@/shared/api";
import { button, control, cx, label } from "@/shared/lib/classes";
import { FactList } from "./FactCard";
import { count, day, Empty, Failed, Line, link, Loaded, readers } from "./parts";
import { usePage, usePages, usePublish, useRename, useStateFact, useUnpublish } from "./queries";
import { hashes } from "./route";

const same = (a: KnowledgeLine, b: KnowledgeLine) => a.fact_id === b.fact_id && a.statement === b.statement;

function Title({ detail }: { detail: KnowledgePageDetail }) {
  const rename = useRename();
  const [title, setTitle] = useState<string | null>(null);
  const { page } = detail;
  if (title === null) {
    return (
      <div className="flex flex-wrap items-baseline gap-x-3">
        <h2 className="min-w-0 text-lg font-semibold break-words">{page.title}</h2>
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

function Editing({ detail }: { detail: KnowledgePageDetail }) {
  const publish = usePublish();
  const unpublish = useUnpublish();
  const pages = usePages(true);
  const { page, lines = [], draft, facts = [], versions = [] } = detail;
  const next = draft ?? [];
  const added = next.filter((line) => !lines.some((old) => same(old, line)));
  const removed = lines.filter((line) => !next.some((now) => now.fact_id === line.fact_id));
  const isPublished = page.published_version != null;
  const differs = page.unpublished_changes || !isPublished;
  return (
    <>
      {(next.length > 0 || isPublished) && (
        <section aria-label="Publishing" className="flex flex-col gap-2 rounded-xl border border-line p-3">
          {differs && next.length > 0 && (
            <>
              <h3 className={label}>{isPublished ? "What publishing now changes" : "What would be published"}</h3>
              <ul className="knowledge-draft">
                {added.map((line) => (
                  <Line key={line.fact_id} line={line} mark={isPublished ? (lines.some((old) => old.fact_id === line.fact_id) ? "Changed" : "New") : undefined} />
                ))}
              </ul>
              {removed.map((line) => (
                <p key={line.fact_id} className="text-sm text-ink-2">
                  Taken off: <s>{line.statement}</s>
                </p>
              ))}
            </>
          )}
          <div className="flex flex-wrap items-center gap-2">
            {differs && next.length > 0 && (
              <button type="button" className={cx(button, "font-semibold")} disabled={publish.isPending} onClick={() => publish.mutate({ id: page.id, expected: page.published_version ?? null })}>
                {publish.isPending ? "Publishing…" : "Publish"}
              </button>
            )}
            {!differs && <span className="text-xs text-muted">Published as it stands.</span>}
            {/* At the far end: it asks nothing, and in Publish's place a second click on Publish landed on it. */}
            {isPublished && (
              <button type="button" className={cx(button, "ml-auto")} disabled={unpublish.isPending} title="The assistants and the readers no longer have it. Its lines stay here" onClick={() => unpublish.mutate(page.id)}>
                Take it away from readers
              </button>
            )}
          </div>
          <Failed error={publish.error ?? unpublish.error} doing={publish.error ? "publish it" : "take it away"} />
        </section>
      )}
      <section aria-label="To review" className="flex flex-col gap-2">
        {facts.length > 0 && <h3 className={label}>{count(facts.length, "line", "lines")} to review</h3>}
        <FactList facts={facts} pages={pages.data?.pages ?? []} />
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
    </>
  );
}

export function PageView({ id, names }: { id: string; names: Record<string, string> }) {
  const query = usePage(id);
  const { data } = query;
  if (query.isError && !data && "status" in query.error && query.error.status === 404) return <Empty>This page does not exist, is not published, or is not yours to read.</Empty>;
  return (
    <Loaded query={query} what="the page">
      {data && (
        <article className="knowledge-page flex flex-col gap-4">
          <header className="flex flex-col gap-1">
            <Title detail={data} />
            {data.page.question && data.page.question !== data.page.title && <p className="text-sm text-ink-2">Started from the question “{data.page.question}”</p>}
            <p className="text-xs text-muted">
              {readers(data.page.domains, names)}
              {data.published_at ? ` · published ${day(data.published_at)}` : " · not published"} ·{" "}
              <a className={link} href={hashes.around(id)}>
                What it connects to
              </a>
            </p>
          </header>
          {(data.lines ?? []).length > 0 && (
            <ul className="knowledge-lines">
              {(data.lines ?? []).map((line) => (
                <Line key={line.fact_id} line={line} />
              ))}
            </ul>
          )}
          {data.can_edit && <Editing detail={data} />}
        </article>
      )}
    </Loaded>
  );
}
