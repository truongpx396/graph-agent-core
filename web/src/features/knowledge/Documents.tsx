import type { KnowledgeDocumentStatus, KnowledgeFact } from "@/shared/api";
import { cx, label } from "@/shared/lib/classes";
import { FactList } from "./FactCard";
import { card, count, day, Empty, link, Loaded, readers } from "./parts";
import { useChanges, useDocuments, usePages } from "./queries";
import { hashes } from "./route";

const STATUS: Record<KnowledgeDocumentStatus["status"], string> = { waiting: "Waiting to be read", reading: "Being read", read: "Read", failed: "Could not be read" };

function outcome(doc: KnowledgeDocumentStatus): string {
  const parts = [STATUS[doc.status]];
  if (doc.status === "read") parts.push(count(doc.facts ?? 0, "statement", "statements"));
  if (doc.dropped) parts.push(`${doc.dropped} left out: the check could not match them to the document's words`);
  if (doc.unread) parts.push(`its last ${count(doc.unread, "sentence", "sentences")} not read: it is too long`);
  return parts.join(" · ");
}

/** The documents read into the pages, and how each reading went. */
export function DocumentsList({ names }: { names: Record<string, string> }) {
  const query = useDocuments();
  const documents = query.data?.documents ?? [];
  return (
    <Loaded query={query} what="the documents">
      {query.data && !query.data.can_edit ? (
        <Empty>This list is for the people who maintain the documents. Your account isn't one of them.</Empty>
      ) : (
        documents.length === 0 && <Empty>No document has been read yet. One uploaded from now on shows here.</Empty>
      )}
      <ul className="flex flex-col gap-2">
        {documents.map((doc) => (
          <li key={doc.id} className={cx("knowledge-document flex flex-col gap-1", card)}>
            <div className="flex flex-wrap items-baseline gap-x-3">
              <a href={hashes.document(doc.id)} className={cx(link, "min-w-0 text-sm break-words")}>
                {doc.title}
              </a>
              {doc.changed && <span className="text-xs text-muted">A newer version</span>}
              {doc.status === "read" && (doc.facts ?? 0) > 0 && (
                <a href={hashes.changes(doc.id)} className={cx(link, "ml-auto text-xs")}>
                  What it changes
                </a>
              )}
            </div>
            <p className={cx("text-xs", doc.status === "failed" ? "text-danger" : "text-ink-2")}>
              {outcome(doc)}
              {doc.error && `: ${doc.error}`}
            </p>
            <p className="text-xs text-muted">
              {readers(doc.domains, names)}
              {doc.queued_at && ` · uploaded ${day(doc.queued_at)}`}
            </p>
          </li>
        ))}
      </ul>
    </Loaded>
  );
}

const open = (fact: KnowledgeFact) => fact.state === "waiting" || (fact.state === "accepted" && fact.gone);
const WAS: Partial<Record<KnowledgeFact["state"], string>> = { accepted: "On the page", repeat: "Says what the page says already", replaced: "Replaced since" };

/** One document, and every page it touches: what it adds, what it contradicts or replaces, and which lines it no longer bears out. */
export function DocumentChanges({ id }: { id: string }) {
  const query = useChanges(id);
  const all = usePages(true);
  const { data } = query;
  const pages = data?.pages ?? [];
  const facts = pages.flatMap((page) => page.facts);
  const conflicts = new Set(facts.filter((fact) => open(fact) && !fact.gone && (fact.relation === "replaces" || fact.relation === "conflicts")).map((fact) => fact.id)).size;
  const gone = facts.filter((fact) => fact.gone).length;
  const fresh = new Set(facts.filter((fact) => fact.state === "waiting" && fact.relation === "new").map((fact) => fact.id)).size;
  return (
    <Loaded query={query} what="what the document changes">
      {data && (
        <>
          <div>
            <h2 className="text-base font-semibold break-words">
              <a href={hashes.document(data.document.id)} className={link}>
                {data.document.title}
              </a>
            </h2>
            <p className="document-summary text-sm text-ink-2">
              {[`Touches ${count(pages.length, "page", "pages")}`, conflicts > 0 && `${count(conflicts, "line changes or contradicts", "lines change or contradict")} what is known`, gone > 0 && `${count(gone, "line is", "lines are")} no longer in it`, fresh > 0 && `${fresh} new to review`]
                .filter(Boolean)
                .join(" · ")}
            </p>
          </div>
          {pages.map(({ page, facts: here }) => (
            <section key={page.id} aria-label={page.title} className="changed-page flex flex-col gap-2">
              <h3 className="text-sm">
                <a href={hashes.page(page.id)} className={link}>
                  {page.title}
                </a>
              </h3>
              <FactList facts={here.filter(open)} pages={all.data?.pages ?? []} />
              {here
                .filter((fact) => !open(fact))
                .map((fact) => (
                  <p key={fact.id} className="text-sm break-words text-ink-2">
                    <span className={label}>{WAS[fact.state] ?? "Decided"}:</span> {fact.statement}
                  </p>
                ))}
            </section>
          ))}
        </>
      )}
    </Loaded>
  );
}
