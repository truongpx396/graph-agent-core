import { button, cx } from "@/shared/lib/classes";
import type { Suggestion } from "./domains";
import { tagsOf } from "./tags";

/** Questions to try. `tags`: with what each is meant to exercise, for who is trying the agent out rather than starting to use it. */
export function Questions({ questions, tags = false, disabled = false, onAsk }: { questions: Suggestion[]; tags?: boolean; disabled?: boolean; onAsk: (question: string) => void }) {
  return questions.map((question) => (
    <button key={question.text} type="button" className={cx(button, "suggested-question px-3 py-2.5 text-left")} disabled={disabled} onClick={() => onAsk(question.text)}>
      {question.text}
      {tags && <span className="mt-1 flex flex-wrap gap-1 empty:hidden">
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
      </span>}
    </button>
  ));
}
