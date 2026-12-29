import { button, cx } from "@/shared/lib/classes";
import type { Suggestion } from "./domains";
import { tagsOf } from "./tags";

/** Questions to try, each with tags for what it is meant to exercise: the tools it calls, the route it takes. */
export function Questions({ questions, disabled = false, onAsk }: { questions: Suggestion[]; disabled?: boolean; onAsk: (question: string) => void }) {
  return questions.map((question) => (
    <button key={question.text} type="button" className={cx(button, "suggested-question px-3 py-2.5 text-left")} disabled={disabled} onClick={() => onAsk(question.text)}>
      {question.text}
      <span className="mt-1 flex flex-wrap gap-1 empty:hidden">
        {tagsOf(question).map((tag) => (
          <span
            key={tag.text}
            className={cx(
              "rounded border px-1 py-px text-xs leading-tight [overflow-wrap:anywhere]",
              tag.kind === "route" ? "border-accent font-semibold text-accent" : "border-line text-muted",
            )}
          >
            {tag.text}
          </span>
        ))}
      </span>
    </button>
  ));
}
