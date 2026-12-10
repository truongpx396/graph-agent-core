// How far the open conversation's playbook has got (CHANNEL_PATTERNS.md 166): a button beside the context ring, and behind it the playbook's numbered
// steps with what the tool calls so far show of each. The server reads the steps from the skill on disk; a step that names no tool cannot be tracked, because
// the app sees calls, not judgment: once the run has moved past it, it counts as done with a mark of its own (a dashed ring) and is always said to be unverified.
// A tick says a tool ran, never that the step was done well, so each step also says which of its tools ran, what
// the calls that ran were about, and (when its skill says so) that it applies only sometimes (specs/037).
import { useQuery } from "@tanstack/react-query";
import { useCallback, useRef, useState } from "react";
import type { PlaybookProgress, PlaybookStep } from "@/shared/api";

type PlaybookTool = NonNullable<PlaybookStep["tools"]>[number];
import { cx } from "@/shared/lib/classes";
import { readSteps, STEPS_KEY } from "../api";
import { useChat } from "../model/store";
import { useDismiss } from "./useDismiss";

/** While a turn runs here, its steps are read again this often. A turn that settles makes them stale at once (app/wiring.ts). */
export const STEPS_EVERY_MS = 4_000;

export const MARKS: Record<PlaybookStep["status"], { mark: string; text: string; className: string }> = {
  done: { mark: "✓", text: "A tool it names ran", className: "text-success" },
  waiting: { mark: "…", text: "Waiting for an approver", className: "text-accent" },
  declined: { mark: "✕", text: "Declined by a person", className: "text-danger" },
  skipped: { mark: "!", text: "Not run: none of its tools ran before the turn ended (a step answered in words needs none)", className: "text-warning" },
  todo: { mark: "○", text: "Not yet", className: "text-muted" },
  untracked: { mark: "·", text: "Not tracked: it names no tool", className: "text-muted" },
};

// A step with a condition that did not run is not a miss: the skill says it applies only sometimes.
const CONDITIONAL = { mark: "–", text: "Not run: it applies only when its condition holds", className: "text-muted" };

const TOOL_MARKS: Record<NonNullable<PlaybookTool["state"]>, { mark: string; text: string }> = {
  ran: { mark: "✓", text: "ran" },
  waiting: { mark: "…", text: "waiting for an approver" },
  declined: { mark: "✕", text: "declined" },
  not_run: { mark: "○", text: "did not run" },
};

export const markOf = (step: PlaybookStep) => (step.status === "skipped" && step.when ? CONDITIONAL : MARKS[step.status]);

/** How many of a step's tools ran, when it names more than one: "1 of 5 tools ran" is not what a lone tick says. */
function toolCount(step: PlaybookStep): string | null {
  const tools = step.tools ?? [];
  if (tools.length < 2) return null;
  const ran = tools.filter((tool) => tool.state === "ran").length;
  return ran > 0 ? `${ran} of ${tools.length} tools ran` : null;
}

/** The indexes of the judgment steps (they name no tool) the run has moved past: a later step ran, or the run ended with its answer. A step the app cannot see is never
 * "verified", but one the run is past is not "not yet" either. A step the run has not reached stays open, and so does one after the point a stopped run got to. */
export function passedJudgment(progress: Pick<PlaybookProgress, "steps" | "phase">): ReadonlySet<number> {
  const lastRan = progress.steps.findLastIndex((step) => step.status === "done");
  const passed = new Set<number>();
  progress.steps.forEach((step, index) => {
    if (step.status === "untracked" && (progress.phase === "ended" || index < lastRan)) passed.add(index);
  });
  return passed;
}

/** How far the playbook has got, over ALL its steps, and how much of that a tool shows: one sentence for the button and the panel, so the two never disagree. A step done
 * by judgment counts, with its own mark, and is always said to be unverified. */
export function progressCounts(progress: Pick<PlaybookProgress, "steps" | "phase">) {
  const verified = progress.steps.filter((step) => step.status === "done").length;
  const judged = passedJudgment(progress).size;
  const hasJudgment = progress.steps.some((step) => step.status === "untracked");
  return { verified, judged, done: verified + judged, total: progress.steps.length, hasJudgment };
}

export function progressWords(progress: Pick<PlaybookProgress, "steps" | "phase">): string {
  const { verified, judged, done, total, hasJudgment } = progressCounts(progress);
  const how = [hasJudgment && `${verified} verified by a tool`, judged > 0 && `${judged} judgment, unverified`].filter(Boolean).join(", ");
  return `${done} of ${total} steps done${how ? ` · ${how}` : ""}`;
}

// A step with no tool the run has moved past: done by judgment, which nothing can verify. Its own mark (a ring, dashed) beside the tick of a step a tool ran for.
const JUDGED = {
  mark: "✓",
  text: "Passed by judgment: it names no tool, so nothing can verify it. The run moved past it",
  className: "rounded-full border border-dashed border-muted text-muted",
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
  const passed = passedJudgment(progress);
  return (
    // `left-auto m-0`: a dialog centres itself by default.
    <dialog open id="playbookSteps" aria-label="Playbook steps" className="absolute right-0 bottom-full left-auto z-10 m-0 mb-2 w-88 rounded-xl border border-line bg-elevated p-3 text-xs text-ink-2 shadow-card">
      <div className="flex items-baseline justify-between gap-2">
        <span className="font-mono font-bold text-ink">{progress.skill}</span>
        <span id="playbookPhase" className="text-muted">
          {PHASES[progress.phase]}
        </span>
      </div>
      <p id="playbookSummary" className="mt-1 text-ink">
        {progressWords(progress)}
      </p>
      <NotLoaded progress={progress} />
      <ol className="relative mt-2 flex max-h-[50vh] flex-col gap-1.5 overflow-y-auto">
        {progress.steps.map((step, index) => {
          const judged = passed.has(index);
          const mark = judged ? JUDGED : markOf(step);
          const tools = step.tools ?? [];
          const several = tools.length > 1;
          const count = toolCount(step);
          return (
            // The step's title and tools come from the skill on disk, never from the conversation.
            <li key={step.title} className="playbook-step flex gap-2" data-status={step.status} data-judged={judged || undefined} title={mark.text}>
              <span className={cx("size-4 shrink-0 text-center leading-[0.9rem] font-bold", mark.className)} aria-hidden="true">
                {mark.mark}
              </span>
              <div className="min-w-0">
                <div className="text-ink">
                  {index + 1}. {step.title}
                </div>
                {step.when && <div className="playbook-when text-muted italic">Only when {step.when}</div>}
                {step.status === "untracked" && (
                  <div className="playbook-untracked text-muted italic">{judged ? "Judgment: passed, not verifiable" : "Judgment: not tracked, not yet reached"}</div>
                )}
                {tools.length > 0 && (
                  <div className="playbook-tools text-muted">
                    {tools.map((tool, at) => {
                      const state = TOOL_MARKS[tool.state ?? "not_run"];
                      return (
                        <span key={tool.name} data-state={tool.state ?? "not_run"} title={`${tool.label}: ${state.text}`}>
                          {at > 0 && " · "}
                          {several && <span aria-hidden="true">{state.mark} </span>}
                          {tool.label}
                          {several && <span className="sr-only"> ({state.text})</span>}
                        </span>
                      );
                    })}
                    {count && <span className="playbook-count text-ink-2"> — {count}</span>}
                  </div>
                )}
                {(step.calls ?? []).map((call) => (
                  // What the call was about is the model's own argument, shown as the answer trail shows it: a reader checks it against the step.
                  <div key={call.call_id} className="playbook-call truncate font-mono text-[0.68rem] text-ink-2" title={[call.label, call.subject, call.summary].filter(Boolean).join(" · ")}>
                    {call.label}
                    {call.subject ? ` · ${call.subject}` : ""}
                    {call.summary ? ` — ${call.summary}` : ""}
                  </div>
                ))}
                <span className="sr-only">{mark.text}</span>
              </div>
            </li>
          );
        })}
      </ol>
      <div className="mt-2 border-t border-line pt-2 text-muted">
        A tick means a tool the step names ran, not that the step was done well: read what each call was about. The app cannot see a step that is only judgment.
      </div>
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
  const { done, total } = progressCounts(data);
  // The button says the same as the panel's first line (`progressWords`), in the short form: "4/6".
  // A step with a condition that did not run is not a miss.
  const attention = !data.loaded || data.steps.some((step) => (step.status === "skipped" && !step.when) || step.status === "declined");
  return (
    <div ref={box} className="relative flex items-center">
      <button
        type="button"
        id="stepsButton"
        className={cx(
          "flex cursor-pointer items-center gap-1.5 rounded-full border px-2.5 py-1 font-mono text-[0.7rem] text-muted hover:bg-surface-hover focus-visible:outline-2 focus-visible:outline-accent",
          attention ? "border-warning" : "border-line",
        )}
        title={progressWords(data)}
        aria-label={`Playbook steps: ${progressWords(data)}`}
        aria-expanded={open}
        onClick={() => setOpen((was) => !was)}
      >
        <ListIcon />
        {done}/{total}
      </button>
      {open && <Panel progress={data} />}
    </div>
  );
}
