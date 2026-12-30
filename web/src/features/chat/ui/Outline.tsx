import { useCallback, useRef, useState } from "react";
import { cx, pill, popover } from "@/shared/lib/classes";
import { useDismiss } from "@/shared/lib/useDismiss";
import { Icon } from "@/shared/ui/icons";
import { useChat } from "../model/store";
import { entryId, type History, MESSAGES_ID } from "./Transcript";

// `shrink-0`: a long list scrolls, it does not squeeze its rows.
const row = "outline-item block w-full shrink-0 cursor-pointer rounded-lg px-3 py-2 text-left text-sm hover:bg-surface-hover focus-visible:outline-2 focus-visible:outline-accent phone:min-h-11";

/** The questions asked in the open conversation, each a way back to it: a long answer otherwise has to be scrolled past to find where it began. */
export function Outline({ history }: { history: History }) {
  const live = useChat((state) => state.entries);
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const close = useCallback(() => setOpen(false), []);
  useDismiss(open, close, box);
  const questions = [...history.entries, ...live].flatMap((entry) => (entry.kind === "user" ? [{ id: entry.id, text: entry.text }] : []));
  // One question is on screen already, or one scroll away.
  if (questions.length < 2) return null;
  // The transcript lets go of its end by itself once the view has moved up (Transcript.tsx).
  const goTo = (top: (messages: HTMLElement) => number) => {
    const messages = document.getElementById(MESSAGES_ID);
    if (messages) messages.scrollTop = top(messages);
    close();
  };
  return (
    <div ref={box} className="relative">
      <button type="button" id="outlineButton" className={pill} title="The questions in this conversation" aria-label={`${questions.length} questions`} aria-expanded={open} onClick={() => setOpen(!open)}>
        <Icon name="questions" label="" />
        {questions.length}
        <span className="phone:hidden">questions</span>
      </button>
      {open && (
        <dialog open id="outline" aria-label="Questions in this conversation" className={cx(popover, "desk:top-full desk:right-0 desk:bottom-auto desk:left-auto desk:mt-2 desk:w-sm")}>
          <div className="relative flex max-h-[60vh] flex-col gap-1.5 overflow-y-auto">
            {/* What is not loaded yet is not in the list, and the list says so. */}
            {history.hasEarlier && (
              <button type="button" className={cx(row, "text-accent")} disabled={history.loadingEarlier} onClick={history.loadEarlier}>
                Load earlier messages
              </button>
            )}
            {questions.map((question) => (
              <button key={question.id} type="button" className={cx(row, "bg-surface text-ink")} title={question.text} onClick={() => goTo(() => (document.getElementById(entryId(question.id))?.offsetTop ?? 0) - 8)}>
                <span className="line-clamp-2 wrap-anywhere">{question.text}</span>
              </button>
            ))}
            <button type="button" className={cx(row, "font-semibold text-accent")} onClick={() => goTo((messages) => messages.scrollHeight)}>
              Go to the newest message
            </button>
          </div>
        </dialog>
      )}
    </div>
  );
}
