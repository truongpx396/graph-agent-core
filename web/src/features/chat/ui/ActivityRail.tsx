// What the agent did, one row per tool call, in the server's words. A tool's identifier is never shown. A specialist's calls sit under the
// call that handed it the work. While the turn runs the rows are open and only the running ones move; afterwards they fold to one line.
import { useState } from "react";
import { cx } from "@/shared/lib/classes";
import { Icon, type IconName, TIER_NAMES } from "@/shared/ui/icons";
import type { Step } from "../model/entry";

function seconds(ms: number): string {
  if (ms < 50) return "<0.1 s";
  return ms < 1000 ? `${(ms / 1000).toFixed(1)} s` : `${Math.round(ms / 1000)} s`;
}

// Longer than this and the result has a line of its own under the step, where it wraps: beside the label it was cut to a few words, and a tooltip is no
// help on a phone.
const SHORT = 32;

/** What came of a step: a few words beside its label, and what does not fit there on the line below. */
function resultOf(step: Step): { beside: string | null; below: string | null } {
  const { outcome, summary } = step;
  if (outcome === "refused") return { beside: "Not allowed", below: summary };
  // Neutral: a step the agent recovers from is not the turn failing.
  if (outcome === "error") return { beside: "Didn't work", below: summary };
  return summary && summary.length > SHORT ? { beside: null, below: summary } : { beside: summary, below: null };
}

function iconOf(step: Step): { name: IconName; label: string } {
  if (step.outcome === "refused") return { name: "lock", label: "Blocked" };
  // Handing the work to another agent is not just another read. A specialist can only read, so the shape hides no risk.
  if (step.tool === "run_subagent") return { name: "robot", label: "Specialist" };
  return { name: step.tier ?? "unknown", label: step.tier ? TIER_NAMES[step.tier] : "Step" };
}

/** Call ids are the model's, and nothing keeps two runs' ids apart: a key says whose the call is too. */
const keyOf = (step: Step) => `${step.parentCallId ?? ""}/${step.callId}`;

const NONE: Step[] = [];

/** `own`: what a specialist did for this call. */
function Row({ step, own = NONE }: { step: Step; own?: Step[] }) {
  const { beside, below } = resultOf(step);
  return (
    <li>
      <div className={cx("tool-activity-line flex items-center gap-1.5 py-0.5", step.outcome !== "running" && "done")}>
        <Icon {...iconOf(step)} />
        <span className={cx("min-w-0 flex-1 truncate", step.outcome === "running" && "shimmer")} title={step.subject ? `${step.label} · ${step.subject}` : undefined}>
          {step.label}
          {step.subject && <span className="step-subject text-ink-2"> · {step.subject}</span>}
        </span>
        {step.autoApproved && <span className="step-unasked shrink-0 font-medium text-accent">without asking</span>}
        {beside && <span className="max-w-[50%] shrink-0 truncate text-ink-2">{beside}</span>}
        {step.durationMs !== null && <span className="shrink-0 font-mono text-xs">{seconds(step.durationMs)}</span>}
      </div>
      {below && <div className="step-result break-words pb-1 pl-5 text-ink-2">{below}</div>}
      {own.length > 0 && (
        <ul className="step-children ml-1.5 border-l border-line pl-3">
          {own.map((child) => (
            <Row key={keyOf(child)} step={child} />
          ))}
        </ul>
      )}
    </li>
  );
}

/** A specialist's call that names no delegating call on screen (an older server) goes under the specialist's name instead. */
function groups(steps: Step[]): { subagent: string | null; steps: Step[] }[] {
  return steps.reduce<{ subagent: string | null; steps: Step[] }[]>((all, step) => {
    const last = all.at(-1);
    if (last && last.subagent === step.subagent) last.steps.push(step);
    else all.push({ subagent: step.subagent, steps: [step] });
    return all;
  }, []);
}

export function ActivityRail({ steps, done, workedMs }: { steps: Step[]; done: boolean; workedMs: number }) {
  const [opened, setOpened] = useState(false);
  if (steps.length === 0) return null;
  const open = !done || opened;
  const delegations = new Set(steps.filter((step) => step.parentCallId === null).map((step) => step.callId));
  const unnested = steps.filter((step) => step.parentCallId === null || !delegations.has(step.parentCallId));
  const count = `${steps.length} step${steps.length === 1 ? "" : "s"}`;
  // Said on the folded line too: a write nobody was asked about must not be one click away from being seen.
  const unasked = steps.filter((step) => step.autoApproved).length;
  return (
    <div className="tool-activity mb-1.5 text-xs text-muted">
      {done && (
        <button type="button" className="activity-summary cursor-pointer font-medium hover:text-ink" aria-expanded={opened} onClick={() => setOpened(!opened)}>
          Worked for {seconds(workedMs)} · {count}
          {unasked > 0 && ` · ${unasked} without asking`} {opened ? "▾" : "▸"}
        </button>
      )}
      {open &&
        groups(unnested).map((group) => (
          <div key={group.steps[0] && keyOf(group.steps[0])} className={cx(group.subagent && "ml-2 border-l border-line pl-2.5")}>
            {group.subagent && <div className="py-0.5">Asked the {group.subagent} subagent</div>}
            <ul>
              {group.steps.map((step) => (
                <Row key={keyOf(step)} step={step} own={steps.filter((child) => step.parentCallId === null && child.parentCallId === step.callId)} />
              ))}
            </ul>
          </div>
        ))}
    </div>
  );
}
