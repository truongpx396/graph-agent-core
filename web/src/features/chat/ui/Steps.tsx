// How far the open conversation's playbook has got (CHANNEL_PATTERNS.md 166): a button beside the context ring, and behind it the playbook's numbered
// steps with what the tool calls so far show of each. The server reads the steps from the skill on disk; a step that names no tool is not tracked,
// because the app sees calls, not judgment.
import { useQuery } from "@tanstack/react-query";
import { useCallback, useRef, useState } from "react";
import type { PlaybookProgress, PlaybookStep } from "@/shared/api";
import { cx } from "@/shared/lib/classes";
import { readSteps, STEPS_KEY } from "../api";
import { useChat } from "../model/store";
import { useDismiss } from "./useDismiss";

/** While a turn runs here, its steps are read again this often. A turn that settles makes them stale at once (app/wiring.ts). */
export const STEPS_EVERY_MS = 4_000;

export const MARKS: Record<PlaybookStep["status"], { mark: string; text: string; className: string }> = {
  done: { mark: "✓", text: "Done: a tool it names ran", className: "text-success" },
  waiting: { mark: "…", text: "Waiting for an approver", className: "text-accent" },
  declined: { mark: "✕", text: "Declined by a person", className: "text-danger" },
  skipped: { mark: "!", text: "Not done: none of its tools ran before the turn ended (a step answered in words needs none)", className: "text-warning" },
  todo: { mark: "○", text: "Not yet", className: "text-muted" },
  untracked: { mark: "·", text: "Not tracked: it names no tool", className: "text-muted" },
};

const PHASES: Record<PlaybookProgress["phase"], string> = {
  running: "Working",
  waiting: "Waiting for an approver",
  ended: "Finished",
  stopped: "Stopped before an answer",
};

function ListIcon() {
  return (
    <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" aria-hidden="true" className="size-3.5">
      <path d="M8 5h9M8 10h9M8 15h9" />
      <path d="m2.5 5 1.2 1.2L6 4M2.5 10l1.2 1.2L6 9" />
      <circle cx="4" cy="15" r="1.2" />
    </svg>
  );
}

function NotLoaded({ progress }: { progress: PlaybookProgress }) {
  if (progress.loaded) return null;
  const others = progress.also_loaded ?? [];
  return (
    <p id="playbookNotLoaded" className="mt-2 rounded-lg bg-warning-soft px-2 py-1.5 text-ink">
      {others.length > 0 ? `The agent loaded ${others.join(", ")} instead of this playbook.` : "The agent has not loaded this playbook."}
    </p>
  );
}

function Panel({ progress }: { progress: PlaybookProgress }) {
  return (
    // `left-auto m-0`: a dialog centres itself by default.
    <dialog open id="playbookSteps" aria-label="Playbook steps" className="absolute right-0 bottom-full left-auto z-10 m-0 mb-2 w-88 rounded-xl border border-line bg-elevated p-3 text-xs text-ink-2 shadow-card">
      <div className="flex items-baseline justify-between gap-2">
        <span className="font-mono font-bold text-ink">{progress.skill}</span>
        <span id="playbookPhase" className="text-muted">
          {PHASES[progress.phase]}
        </span>
      </div>
      <NotLoaded progress={progress} />
      <ol className="relative mt-2 flex max-h-[50vh] flex-col gap-1.5 overflow-y-auto">
        {progress.steps.map((step, index) => {
          const mark = MARKS[step.status];
          return (
            // The step's title and tools come from the skill on disk, never from the conversation.
            <li key={step.title} className="playbook-step flex gap-2" data-status={step.status} title={mark.text}>
              <span className={cx("w-4 shrink-0 text-center font-bold", mark.className)} aria-hidden="true">
                {mark.mark}
              </span>
              <div className="min-w-0">
                <div className="text-ink">
                  {index + 1}. {step.title}
                </div>
                {(step.tools ?? []).length > 0 && <div className="text-muted">{(step.tools ?? []).map((tool) => tool.label).join(" · ")}</div>}
                <span className="sr-only">{mark.text}</span>
              </div>
            </li>
          );
        })}
      </ol>
      <div className="mt-2 border-t border-line pt-2 text-muted">A step counts as done when a tool it names ran. The app cannot see a step that is only judgment.</div>
    </dialog>
  );
}

export function Steps() {
  const threadId = useChat((state) => state.threadId);
  // As for the context ring: a new conversation is nothing the server knows of until its first turn settles.
  const readable = useChat((state) => state.historyThreadId !== null || (state.entries.length > 0 && state.turn?.phase !== "streaming"));
  const working = useChat((state) => state.turn?.phase === "streaming");
  const { data } = useQuery({
    queryKey: [STEPS_KEY, threadId],
    queryFn: () => readSteps(threadId),
    enabled: readable,
    refetchInterval: working ? STEPS_EVERY_MS : false,
    retry: false,
  });
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const close = useCallback(() => setOpen(false), []);
  useDismiss(open, close, box);

  // No playbook, or the steps could not be read: there is nothing to show, and the context ring beside it already offers a retry.
  if (!data) return null;
  const done = data.steps.filter((step) => step.status === "done").length;
  const tracked = data.steps.filter((step) => step.status !== "untracked").length;
  const attention = !data.loaded || data.steps.some((step) => step.status === "skipped" || step.status === "declined");
  return (
    <div ref={box} className="relative flex items-center">
      <button
        type="button"
        id="stepsButton"
        className={cx(
          "flex cursor-pointer items-center gap-1.5 rounded-full border px-2.5 py-1 font-mono text-[0.7rem] text-muted hover:bg-surface-hover focus-visible:outline-2 focus-visible:outline-accent",
          attention ? "border-warning" : "border-line",
        )}
        title="Playbook steps"
        aria-label={`Playbook steps: ${done} of ${tracked} tracked steps done`}
        aria-expanded={open}
        onClick={() => setOpen((was) => !was)}
      >
        <ListIcon />
        {done}/{tracked}
      </button>
      {open && <Panel progress={data} />}
    </div>
  );
}
