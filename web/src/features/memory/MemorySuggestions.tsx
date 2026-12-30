// Facts from this conversation the assistant could remember for later ones (RETRIEVAL_AND_MODEL_PATTERNS.md 223). Each shows exactly what would be saved and the person's own words
// it came from; nothing is saved until they press Remember. The classes `memory-suggestions` and `memory-suggestion` are what the tests find them by.
import { button, cx } from "@/shared/lib/classes";
import { type Shown, useAnswer } from "./queries";

const quiet = "cursor-pointer rounded-lg px-2 py-1.5 text-sm text-muted enabled:hover:text-ink focus-visible:outline-2 focus-visible:outline-accent disabled:cursor-default disabled:opacity-50 phone:min-h-11";

function Item({ item }: { item: Shown }) {
  const { mutate, isPending, isError } = useAnswer();
  const answer = (remember: boolean) => mutate({ id: item.id, remember });
  return (
    <li className="memory-suggestion flex flex-wrap items-center gap-x-3 gap-y-1.5 py-2">
      <div className="min-w-48 flex-1">
        <p className="text-sm text-ink wrap-anywhere">{item.fact}</p>
        <p className="text-xs text-muted wrap-anywhere">You said: “{item.said}”</p>
        {isError && <p className="text-xs text-danger">Couldn't {item.saved ? "forget" : "save"} this. Try again.</p>}
      </div>
      <div className="flex shrink-0 items-center gap-1">
        {item.saved ? (
          <>
            <output className="text-sm text-ink-2">Remembered</output>
            <button type="button" className={quiet} aria-label={`Forget: ${item.fact}`} disabled={isPending} onClick={() => answer(false)}>
              Forget
            </button>
          </>
        ) : (
          <>
            <button type="button" className={cx(button, "phone:min-h-11")} aria-label={`Remember: ${item.fact}`} disabled={isPending} onClick={() => answer(true)}>
              Remember
            </button>
            <button type="button" className={quiet} aria-label={`No thanks: ${item.fact}`} disabled={isPending} onClick={() => answer(false)}>
              No thanks
            </button>
          </>
        )}
      </div>
    </li>
  );
}

export function MemorySuggestions({ suggestions }: { suggestions: Shown[] }) {
  return (
    <section aria-label="Worth remembering?" className="memory-suggestions my-4 rounded-xl border border-line bg-surface px-3.5 py-2.5">
      <h2 className="text-sm font-semibold text-ink">Worth remembering?</h2>
      <p className="text-xs text-muted">Only you see these. Saved ones are used in your later conversations.</p>
      <ul className="mt-1 divide-y divide-line">
        {suggestions.map((item) => (
          <Item key={item.id} item={item} />
        ))}
      </ul>
    </section>
  );
}
