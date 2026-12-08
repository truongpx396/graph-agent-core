// The conversations a deployment's pipeline started (system runs, specs/032), in every domain, apart from the person's own (specs/034, Part 4): each with the
// playbook and reference it ran for, whether it waits for an answer or stopped before it finished (Part 5), and the tags of what the event was flagged with. The id
// `systemRuns` and the class names `system-run-item`, `system-run-waiting` and `system-run-stopped` are what the tests find it by.
import { useChat } from "@/features/chat";
import type { SessionSummary } from "@/shared/api";
import { label } from "@/shared/lib/classes";
import { useNow } from "@/shared/lib/useNow";
import { ago } from "./ago";
import { accessOf, openIn } from "./openSession";
import { useSessions } from "./queries";
import { isCritical, RunTags } from "./tags";

/** Why a run's last turn ended before it finished, as its row says (RUNTIME_PATTERNS.md 163). */
export const STOPPED: Record<NonNullable<SessionSummary["stopped"]>, string> = { timeout: "timed out", cancelled: "stopped by a person", error: "failed" };

const item =
  "system-run-item block w-full cursor-pointer rounded-lg px-2.5 py-1.5 text-left text-[0.82rem] text-ink-2 focus-visible:outline-2 focus-visible:outline-accent enabled:hover:bg-surface-hover disabled:cursor-default disabled:opacity-50 aria-[current=page]:bg-surface-hover aria-[current=page]:text-ink";

export function SystemRuns({ ready, signedOut, names }: { ready: boolean; signedOut: boolean; names: Record<string, string> }) {
  const threadId = useChat((state) => state.threadId);
  const streaming = useChat((state) => state.turn?.phase === "streaming");
  const { data: sessions = [] } = useSessions(ready && !signedOut);
  const now = useNow(60_000);
  const runs = sessions.filter((session) => session.system_run);
  // Most people never see one: only the team the operator named does.
  if (signedOut || runs.length === 0) return null;
  // What waits for an answer first, then what stopped (nothing more happens to it on its own), then a suspected attack, then the server's order.
  const ordered = runs.toSorted(
    (a, b) => Number(b.waiting) - Number(a.waiting) || Number(Boolean(b.stopped)) - Number(Boolean(a.stopped)) || Number(isCritical(b.labels)) - Number(isCritical(a.labels)),
  );
  const waiting = runs.filter((run) => run.waiting).length;
  const stopped = runs.filter((run) => run.stopped).length;
  const counts = [waiting > 0 && `${waiting} waiting`, stopped > 0 && `${stopped} stopped`].filter(Boolean).join(" · ");
  return (
    <section id="systemRuns" aria-label="System runs" className="flex max-h-[30%] shrink-0 flex-col border-t border-line px-2 pt-3 pb-2 max-[700px]:max-h-[25vh]">
      <div className="flex shrink-0 items-center gap-2 px-2">
        <h2 className={label}>System runs</h2>
        <span className="text-[0.68rem] text-muted" title="Started by the deployment's own pipeline (the mail watcher), not by a person">
          {counts || `${runs.length}`}
        </span>
      </div>
      <ul className="relative min-h-0 overflow-y-auto">
        {ordered.map((run) => {
          const domain = run.domain ?? "";
          return (
            <li key={run.thread_id}>
              <button
                type="button"
                className={item}
                title={run.title}
                aria-current={run.thread_id === threadId ? "page" : undefined}
                disabled={streaming || domain === ""}
                onClick={() => void openIn(domain, run.thread_id, accessOf(run))}
              >
                <span className="block truncate font-medium">{run.title}</span>
                <span className="block truncate text-xs text-muted">
                  {names[domain] ?? domain}
                  {run.waiting && <span className="system-run-waiting font-semibold text-accent"> · Waiting for an answer</span>}
                  {run.stopped && <span className="system-run-stopped font-semibold text-danger"> · Stopped: {STOPPED[run.stopped]}</span>} · {ago(run.last_active_at, now)}
                </span>
                <RunTags labels={run.labels} className="mt-1" />
              </button>
            </li>
          );
        })}
      </ul>
    </section>
  );
}
