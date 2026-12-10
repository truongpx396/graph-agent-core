// The conversations a deployment's pipeline started (system runs, specs/032), in every domain, apart from the person's own (specs/034, Part 4): each with the
// playbook and reference it ran for, whether it waits for an answer or stopped before it finished (Part 5), and the tags of what the event was flagged with. The id
// `systemRuns` and the class names `system-run-item`, `system-run-waiting` and `system-run-stopped` are what the tests find it by.
import { Icon, isCritical, RunTags, useChat } from "@/features/chat";
import type { SessionSummary } from "@/shared/api";
import { cx, label } from "@/shared/lib/classes";
import { useNow } from "@/shared/lib/useNow";
import { ago } from "./ago";
import { accessOf, openIn } from "./openSession";
import { useSessions } from "./queries";

/** Why a run's last turn ended before it finished, as its row says (RUNTIME_PATTERNS.md 163). */
export const STOPPED: Record<NonNullable<SessionSummary["stopped"]>, string> = { timeout: "timed out", cancelled: "stopped by a person", error: "failed" };

// A card, not a line of text like the person's own conversations above: a pipeline's run is somebody else's work waiting to be looked at, and its left edge says what state it is in.
const item =
  "system-run-item block w-full cursor-pointer rounded-lg border border-l-[3px] border-line bg-surface px-2.5 py-2 text-left text-[0.82rem] text-ink-2 focus-visible:outline-2 focus-visible:outline-accent enabled:hover:bg-surface-hover disabled:cursor-default aria-[current=page]:bg-surface-hover";

/** `playbook · reference`, as the server builds a run's title (`title_for`). A title in any other shape is shown whole. */
function titleParts(title: string): { name: string; reference: string | null } {
  const at = title.indexOf(" · ");
  return at === -1 ? { name: title, reference: null } : { name: title.slice(0, at), reference: title.slice(at + 3) };
}

/** Where a run stands, as the colour of its left edge: it needs an answer, it failed, it was flagged as an attack, or nothing is asked of anyone. */
function edgeOf(run: SessionSummary): string {
  if (run.stopped || (isCritical(run.labels) && !run.waiting)) return "border-l-danger";
  return run.waiting ? "border-l-accent" : "border-l-line-strong";
}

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
          const title = titleParts(run.title);
          return (
            <li key={run.thread_id} className="mb-1.5">
              <button
                type="button"
                className={cx(item, edgeOf(run))}
                title={run.title}
                aria-current={run.thread_id === threadId ? "page" : undefined}
                disabled={streaming || domain === ""}
                onClick={() => void openIn(domain, run.thread_id, accessOf(run))}
              >
                <span className="flex items-center gap-1.5">
                  <Icon name="robot" label="Started by the pipeline" className="size-3.5 text-muted" />
                  <span className="min-w-0 flex-1 truncate font-medium text-ink">{title.name}</span>
                  {run.waiting && <span className="system-run-waiting shrink-0 rounded-full bg-accent-soft px-1.5 text-[0.68rem] leading-4 font-semibold text-accent">Waiting for an answer</span>}
                  {run.stopped && (
                    <span className="system-run-stopped shrink-0 rounded-full bg-danger-soft px-1.5 text-[0.68rem] leading-4 font-semibold text-danger">Stopped: {STOPPED[run.stopped]}</span>
                  )}
                </span>
                <span className="mt-0.5 block truncate text-xs text-muted">
                  {title.reference && <code className="system-run-ref font-mono">{title.reference}</code>}
                  {title.reference && " · "}
                  {names[domain] ?? domain} · {ago(run.last_active_at, now)}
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
