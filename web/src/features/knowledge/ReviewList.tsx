import { FactList } from "./FactCard";
import { Empty, Loaded } from "./parts";
import { usePages, useReview } from "./queries";

const urgent = (fact: { gone?: boolean; relation: string }) => Number(Boolean(fact.gone) || fact.relation === "replaces" || fact.relation === "conflicts");

/** Everything that waits for a decision, on whichever page: the contradictions first, since a page may be telling people the old rule. */
export function ReviewList() {
  const query = useReview();
  const pages = usePages(true);
  const facts = (query.data?.facts ?? []).toSorted((a, b) => urgent(b) - urgent(a));
  return (
    <Loaded query={query} what="the review">
      {query.data && !query.data.can_edit && <Empty>The review is for the people who maintain the documents. Your account isn't one of them.</Empty>}
      {query.data?.can_edit && (
        <>
          <p className="text-sm text-ink-2">What the documents say that nobody has confirmed. Nothing here reaches a reader or an assistant's page until you accept it and publish its page.</p>
          {facts.length === 0 && <Empty>Nothing to review.</Empty>}
          <FactList facts={facts} pages={pages.data?.pages ?? []} showPage />
          {query.data.more && <p className="text-xs text-muted">There are more. They show as you go through these.</p>}
        </>
      )}
    </Loaded>
  );
}
