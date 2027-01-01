// What people settled in a conversation, for the pages. The person asks, picks, and only then is anything kept, on the review list like a document's facts.
import { useState } from "react";
import type { KnowledgeDraft } from "@/shared/api";
import { button, cx, label } from "@/shared/lib/classes";
import { card, count, Empty, Failed, link, Quote } from "./parts";
import { useFindDrafts, useKeepDrafts } from "./queries";
import { hashes } from "./route";

const ABOUT: Record<KnowledgeDraft["relation"], string | null> = { new: null, same: "The pages say this already", replaces: "Would replace", conflicts: "Contradicts" };

export function Drafts({ threadId }: { threadId: string }) {
  const find = useFindDrafts();
  const keep = useKeepDrafts();
  const [left, setLeft] = useState<ReadonlySet<number>>(new Set());
  const drafts = find.data?.drafts ?? [];
  const picked = drafts.filter((_, i) => !left.has(i));
  const toggle = (i: number) => setLeft((before) => (before.has(i) ? new Set([...before].filter((other) => other !== i)) : new Set([...before, i])));
  if (keep.data) {
    return (
      <div className="flex flex-col items-start gap-2 text-sm">
        <p>{keep.data.kept === 0 ? "Nothing new: they are on the review list already." : `${count(keep.data.kept, "statement waits", "statements wait")} for review. Nothing is published yet.`}</p>
        <a href={hashes.review} className={link}>
          Open the review
        </a>
      </div>
    );
  }
  return (
    <>
      <p className="text-sm text-ink-2">Finds what people in the open conversation stated as a rule or a decision. The assistant's answers are never used, and nothing is kept until you pick it.</p>
      <button
        type="button"
        id="findDrafts"
        className={cx(button, "self-start font-semibold")}
        disabled={find.isPending}
        onClick={() => {
          setLeft(new Set());
          find.mutate(threadId, { onSuccess: ({ drafts: found }) => setLeft(new Set((found ?? []).flatMap((draft, i) => (draft.relation === "same" ? [i] : [])))) });
        }}
      >
        {find.isPending ? "Reading the conversation…" : find.data ? "Read it again" : "Read the conversation"}
      </button>
      <Failed error={find.error} doing="read the conversation" />
      {find.data && drafts.length === 0 && <Empty>People settled nothing in this conversation that belongs on a page.</Empty>}
      <ul className="flex flex-col gap-2">
        {drafts.map((draft, i) => (
          <li key={`${draft.statement} ${draft.quote}`} className={cx("knowledge-found flex items-start gap-3", card)}>
            <input type="checkbox" className="mt-1" aria-label={draft.statement} checked={!left.has(i)} onChange={() => toggle(i)} />
            <div className="flex min-w-0 flex-1 flex-col gap-1.5">
              <p className="text-sm break-words text-ink">{draft.statement}</p>
              <Quote title={draft.said_by} words={draft.quote} />
              <p className="text-xs text-muted">
                <span className={label}>Page:</span> {draft.page_title}
              </p>
              {ABOUT[draft.relation] && draft.other && (
                <p className="text-xs text-ink-2">
                  {ABOUT[draft.relation]}: {draft.other.statement}
                </p>
              )}
            </div>
          </li>
        ))}
      </ul>
      {drafts.length > 0 && (
        <button
          type="button"
          id="keepDrafts"
          className={cx(button, "self-start font-semibold")}
          disabled={keep.isPending || picked.length === 0}
          onClick={() => keep.mutate({ threadId, drafts: picked.map(({ statement, quote, page_title, relation, other }) => ({ statement, quote, page_title, relation, other_id: other?.id ?? null })) })}
        >
          Send {picked.length} to the review
        </button>
      )}
      <Failed error={keep.error} doing="keep them" />
    </>
  );
}
