// The conversations a deployment's pipeline started (system runs, specs/032), in every domain, on a page of their own (specs/034, Part 4; CHANNEL_PATTERNS.md 221): each with the
// playbook and the mail it ran for (its subject when the person may read the team's mail, else its reference; Part 8), whether it waits for an answer or stopped before it finished (Part 5), and the tags of what the event was flagged with. The id
// `systemRuns` and the class names `system-run-item`, `system-run-waiting` and `system-run-stopped` are what the tests find it by.
import { useState } from "react";
import { isCritical, RunTags, useChat } from "@/features/chat";
import type { SessionSummary } from "@/shared/api";
import { control, cx, label, retryLine, skeleton } from "@/shared/lib/classes";
import { useNow } from "@/shared/lib/useNow";
import { Icon } from "@/shared/ui/icons";
import { ago } from "./ago";
import { accessOf, openIn } from "./openSession";
import { useSessions } from "./queries";
import { playbookWords, titleParts } from "./runTitle";
import { matches } from "./search";

/** Why a run's last turn ended before it finished, as its row says (RUNTIME_PATTERNS.md 163). */
export const STOPPED: Record<NonNullable<SessionSummary["stopped"]>, string> = { timeout: "timed out", cancelled: "stopped by a person", error: "failed" };

// A card, not a line of text like the person's own conversations: a pipeline's run is somebody else's work waiting to be looked at, and its left edge says what state it is in.
const item =
  "system-run-item block w-full cursor-pointer rounded-lg border border-l-[3px] border-line bg-page px-2.5 py-2 text-left text-sm text-ink-2 focus-visible:outline-2 focus-visible:outline-accent enabled:hover:bg-surface-hover disabled:cursor-default aria-[current=page]:border-accent aria-[current=page]:bg-accent-soft";

/** Where a run stands, as the colour of its left edge: it needs an answer, it failed, it was flagged as an attack, or nothing is asked of anyone. */
function edgeOf(run: SessionSummary): string {
  if (run.stopped || (isCritical(run.labels) && !run.waiting)) return "border-l-danger";
  return run.waiting ? "border-l-accent" : "border-l-line-strong";
}

/** What a person does about them, most pressing first. The server says whether a run waits or stopped, not whether it is still going, so the last says only what is asked of anyone. */
const GROUPS: { name: string; has: (run: SessionSummary) => boolean }[] = [
  { name: "Waiting for an answer", has: (run) => run.waiting },
  { name: "Stopped before it finished", has: (run) => !run.waiting && Boolean(run.stopped) },
  { name: "No answer needed", has: (run) => !run.waiting && !run.stopped },
];

/** Most people never see one: only the team the operator named does, and only they have the page in the navigation. */
export function useHasRuns(enabled: boolean): boolean {
  const { data: sessions = [] } = useSessions(enabled);
  return sessions.some((session) => session.system_run);
}

function RunCard({ run, names, onOpen }: { run: SessionSummary; names: Record<string, string>; onOpen: () => void }) {
  const threadId = useChat((state) => state.threadId);
  const streaming = useChat((state) => state.turn?.phase === "streaming");
  const now = useNow(60_000);
  const domain = run.domain ?? "";
  const title = titleParts(run.title);
  // A title in any other shape is not a playbook's name, and is shown as it is.
  const playbook = title.reference ? playbookWords(title.name) : title.name;
  return (
    <li>
      <button
        type="button"
        className={cx(item, edgeOf(run))}
        title={run.mail_subject ? `${run.mail_subject} (${run.title})` : run.title}
        aria-current={run.thread_id === threadId ? "page" : undefined}
        disabled={streaming || domain === ""}
        onClick={() => {
          onOpen();
          void openIn(domain, run.thread_id, accessOf(run));
        }}
      >
        <span className="flex items-center gap-1.5">
          <Icon name="robot" label="Started by the pipeline" className="size-3.5 text-muted" />
          <span className={cx("min-w-0 flex-1 truncate font-medium text-ink", run.mail_subject && "system-run-subject")}>{run.mail_subject || playbook}</span>
        </span>
        {/* The mail it is about names it, for who may work the team's mail; for anyone else the playbook does, with the reference to tell two apart. */}
        <span className="mt-0.5 block text-xs text-muted">
          {run.mail_subject && <span className="system-run-playbook">{playbook} · </span>}
          {!run.mail_subject && title.reference && (
            <>
              <code className="system-run-ref font-mono break-all">{title.reference}</code> ·{" "}
            </>
          )}
          {domain && (
            <>
              <span className="system-run-domain" data-domain={domain} title={`Runs in ${names[domain] ?? domain}`}>
                {names[domain] ?? domain}
              </span>{" "}
              ·{" "}
            </>
          )}
          <span className="whitespace-nowrap">{ago(run.last_active_at, now)}</span>
        </span>
        {/* What it needs and what the event was flagged with: a row of their own, so a state never takes the title's room. */}
        <span className="mt-1 flex flex-wrap items-center gap-1 empty:hidden">
          {run.waiting && <span className="system-run-waiting rounded-full bg-accent-soft px-1.5 text-xs font-semibold text-accent">Waiting for an answer</span>}
          {run.stopped && <span className="system-run-stopped rounded-full bg-danger-soft px-1.5 text-xs font-semibold text-danger">Stopped: {STOPPED[run.stopped]}</span>}
          <RunTags labels={run.labels} />
        </span>
      </button>
    </li>
  );
}

/** The list of runs: the column beside the run that is open, as the conversations are beside the chat; on a phone the page itself, until one is chosen. */
export function SystemRuns({ names, onOpen }: { names: Record<string, string>; onOpen: () => void }) {
  const { data: sessions = [], isPending, isError, refetch } = useSessions(true);
  const [typed, setTyped] = useState("");
  const query = typed.trim();
  const runs = sessions.filter((session) => session.system_run);
  const found = runs.filter((run) => matches(run, query));
  return (
    <section id="systemRuns" aria-label="System runs" className="flex min-h-0 flex-1 flex-col">
      <div className="flex shrink-0 flex-col gap-2 px-3 pb-3 phone:px-0">
        <h2 className={cx(label, "phone:hidden")}>System runs</h2>
        <input
          id="runSearch"
          type="search"
          className={cx(control, "w-full")}
          placeholder="Search system runs"
          aria-label="Search system runs"
          title="Searches the playbook, the reference and the subject of the mail"
          autoComplete="off"
          value={typed}
          onChange={(event) => setTyped(event.target.value)}
        />
      </div>
      <div className="relative min-h-0 flex-1 overflow-y-auto border-t border-line px-2 pb-3 phone:px-0">
        {isPending && <div className={cx(skeleton, "mt-3 h-40")} aria-hidden="true" />}
        {isError && runs.length === 0 && (
          <p className={retryLine}>
            Couldn't load the runs ·{" "}
            <button type="button" className="cursor-pointer font-semibold text-accent" onClick={() => void refetch()}>
              Retry
            </button>
          </p>
        )}
        {!isPending && !isError && runs.length === 0 && <p className="system-runs-empty px-2.5 py-3 text-xs text-muted">No run yet.</p>}
        {runs.length > 0 && found.length === 0 && <p className="search-empty px-2.5 py-3 text-xs text-muted">No run has “{query}” in its title.</p>}
        {GROUPS.map(({ name, has }) => {
          // A suspected attack first, then the server's order.
          const rows = found.filter(has).toSorted((a, b) => Number(isCritical(b.labels)) - Number(isCritical(a.labels)));
          return (
            rows.length > 0 && (
              <section key={name} aria-label={name} className="run-group">
                <h3 className="px-1 pt-3 pb-1.5 text-xs font-semibold text-muted">
                  {name} ({rows.length})
                </h3>
                <ul className="flex flex-col gap-1.5">
                  {rows.map((run) => (
                    <RunCard key={run.thread_id} run={run} names={names} onOpen={onOpen} />
                  ))}
                </ul>
              </section>
            )
          );
        })}
      </div>
    </section>
  );
}

/** Beside the list, before a run is chosen. */
export function NoRunOpen() {
  return (
    <div id="noRunOpen" className="flex flex-1 flex-col items-center justify-center gap-2 text-center">
      <Icon name="robot" label="" className="size-8 text-muted" />
      <p className="text-xl font-semibold tracking-tight">Choose a run</p>
      <p className="max-w-sm text-sm text-ink-2">The deployment's own pipeline (the mail watcher) starts these, not a person. Open one to read what the agent did, answer what it asks, or reply to continue it.</p>
    </div>
  );
}
