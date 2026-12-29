import { useCallback, useRef, useState } from "react";
import { cx, pill, popover } from "@/shared/lib/classes";
import { useDismiss } from "@/shared/lib/useDismiss";
import { Icon } from "@/shared/ui/icons";
import { SUGGESTED_QUESTIONS } from "./domains";
import { Questions } from "./Questions";
import { useWorkspace } from "./store";

/** Every question to try with this agent, beside the message box: some only make sense in the middle of a conversation. */
export function TryAsking({ disabled, onAsk }: { disabled: boolean; onAsk: (question: string) => void }) {
  const domain = useWorkspace((state) => state.domain);
  const questions = SUGGESTED_QUESTIONS[domain] ?? [];
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const close = useCallback(() => setOpen(false), []);
  useDismiss(open, close, box);
  if (questions.length === 0) return null;
  return (
    <div ref={box} className="relative">
      <button type="button" id="tryAsking" className={pill} title="Questions to try with this agent" aria-expanded={open} onClick={() => setOpen(!open)}>
        <Icon name="idea" label="" />
        {/* The word gives way on a phone, where the row also holds the context ring. */}
        <span className="phone:sr-only">Try asking</span>
      </button>
      {open && (
        <dialog open id="suggestedQuestions" aria-label="Try asking" className={cx(popover, "desk:right-auto desk:left-0 desk:w-md")}>
          <p className="mb-2 font-bold text-ink" title="Tags say what a question is meant to exercise. A model tag applies when the router is on; a small model does not always follow the rest.">
            Try asking
          </p>
          <div className="relative flex max-h-[55vh] flex-col gap-1.5 overflow-y-auto">
            <Questions
              questions={questions}
              tags
              disabled={disabled}
              onAsk={(question) => {
                close();
                onAsk(question);
              }}
            />
          </div>
        </dialog>
      )}
    </div>
  );
}
