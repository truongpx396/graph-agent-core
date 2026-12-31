// One fact a person has to decide about: what it would say, the document's own words, and, when it changes or contradicts something known, that beside it. The classes
// `fact-card`, `fact-other` and `fact-done` are what the tests find it by.
import { useState } from "react";
import type { KnowledgeDecision, KnowledgeFact, KnowledgePage } from "@/shared/api";
import { button, control, cx, label } from "@/shared/lib/classes";
import { card, day, Failed, link, Quote } from "./parts";
import { useDecide } from "./queries";
import { hashes } from "./route";

const samePeople = (a: KnowledgePage, b: KnowledgePage) => (a.domains ?? []).toSorted().join() === (b.domains ?? []).toSorted().join();

function Side({ name, fact }: { name: string; fact: KnowledgeFact }) {
  return (
    <div className="flex min-w-0 flex-1 flex-col gap-1.5">
      <span className={label}>{name}</span>
      <p className="text-sm break-words text-ink">{fact.statement}</p>
      {fact.effective_on && <p className="text-xs text-ink-2">From {day(fact.effective_on)}</p>}
      {fact.quote && <Quote title={fact.document_title ?? (fact.said_by ? `${fact.said_by}, in a conversation` : null)} words={fact.quote} />}
      {!fact.quote && fact.said_by && <p className="text-xs text-muted">Stated by {fact.said_by}</p>}
    </div>
  );
}

function FactCard({ fact, pages, showPage, pending, onDecide }: { fact: KnowledgeFact; pages: KnowledgePage[]; showPage: boolean; pending: boolean; onDecide: (decision: KnowledgeDecision) => void }) {
  const [wording, setWording] = useState<string | null>(null);
  const [moveTo, setMoveTo] = useState(fact.page_id);
  const here = pages.find((page) => page.id === fact.page_id);
  const others = here ? pages.filter((page) => samePeople(page, here)) : [];
  const beside = !fact.gone && (fact.relation === "replaces" || fact.relation === "conflicts") ? fact.other : null;
  const accept = (replaces: boolean) =>
    onDecide({ decision: "accept", replaces, statement: wording !== null && wording.trim() !== fact.statement ? wording.trim() : null, page_id: moveTo !== fact.page_id ? moveTo : null });
  const busy = pending || wording?.trim() === "";
  return (
    <li className={cx("fact-card flex flex-col gap-3", card)}>
      {showPage && (
        <a href={hashes.page(fact.page_id)} className={cx(link, "text-xs")}>
          {fact.page_title}
        </a>
      )}
      {fact.gone && <p className="text-sm text-ink-2">Its document no longer says this, so it is off the page.</p>}
      {beside && <p className="text-sm font-medium text-ink">{fact.relation === "replaces" ? (beside.state === "accepted" ? "This would replace what the page says now." : "This would replace a statement that waits for you too.") : "This contradicts what is known. Only one of them can be right, or each holds for a different case."}</p>}
      <div className="flex gap-4 phone:flex-col">
        {beside && (
          <div className="fact-other flex min-w-0 flex-1 desk:border-r desk:border-line desk:pr-4">
            <Side name={beside.state === "accepted" ? "Now" : "Also waiting"} fact={beside} />
          </div>
        )}
        <Side name={beside ? "New" : fact.gone ? "Said before" : "Statement"} fact={fact} />
      </div>
      {wording !== null && (
        <div className="flex flex-col gap-2">
          <label className="flex flex-col gap-1">
            <span className={label}>Your wording (the quote stays the document's)</span>
            <textarea className={cx(control, "w-full")} rows={2} maxLength={300} value={wording} onChange={(event) => setWording(event.target.value)} />
          </label>
          {others.length > 1 && (
            <label className="flex flex-col gap-1">
              <span className={label}>Page</span>
              <select className={control} value={moveTo} onChange={(event) => setMoveTo(event.target.value)}>
                {others.map((page) => (
                  <option key={page.id} value={page.id}>
                    {page.title}
                  </option>
                ))}
              </select>
            </label>
          )}
        </div>
      )}
      <div className="flex flex-wrap gap-2">
        {beside ? (
          <>
            <button type="button" className={cx(button, "font-semibold")} disabled={busy} onClick={() => accept(true)}>
              Use the new one
            </button>
            <button type="button" className={button} disabled={busy} onClick={() => accept(false)}>
              Keep both
            </button>
          </>
        ) : (
          <button type="button" className={cx(button, "font-semibold")} disabled={busy} onClick={() => accept(false)}>
            {fact.gone ? "Keep it as my own statement" : "Accept"}
          </button>
        )}
        {!fact.gone && (
          <button type="button" className={button} aria-pressed={wording !== null} onClick={() => setWording(wording === null ? fact.statement : null)}>
            {wording === null ? "Reword" : "Keep the wording"}
          </button>
        )}
        <button type="button" className={button} disabled={pending} onClick={() => onDecide({ decision: "reject", replaces: false })}>
          {fact.gone ? "Leave it off" : beside ? "Keep the old one" : "Reject"}
        </button>
      </div>
    </li>
  );
}

/** Facts to decide about, and the last decision with a way back: a decided fact leaves the list, so its card cannot offer one. */
export function FactList({ facts, pages, showPage = false }: { facts: KnowledgeFact[]; pages: KnowledgePage[]; showPage?: boolean }) {
  const decide = useDecide();
  const [last, setLast] = useState<{ fact: KnowledgeFact; words: string } | null>(null);
  const change = (fact: KnowledgeFact, decision: KnowledgeDecision) =>
    decide.mutate(
      { id: fact.id, ...decision },
      { onSuccess: () => setLast(decision.decision === "reopen" ? null : { fact, words: decision.decision === "accept" ? "Accepted, and shown once its page is published" : fact.gone ? "Left off" : "Rejected" }) },
    );
  return (
    <div className="flex flex-col gap-2">
      <output className="fact-done block text-xs empty:hidden">
        {decide.isError ? (
          <Failed error={decide.error} doing="save that" />
        ) : (
          last && (
            <span className="flex items-center gap-2 text-ink-2">
              <span className="min-w-0 truncate">
                {last.words}: {last.fact.statement}
              </span>
              <button type="button" className={cx(link, "shrink-0")} disabled={decide.isPending} onClick={() => change(last.fact, { decision: "reopen", replaces: false })}>
                Undo
              </button>
            </span>
          )
        )}
      </output>
      <ul className="flex flex-col gap-2 empty:hidden">
        {facts.map((fact) => (
          <FactCard key={fact.id} fact={fact} pages={pages} showPage={showPage} pending={decide.isPending} onDecide={(decision) => change(fact, decision)} />
        ))}
      </ul>
    </div>
  );
}
