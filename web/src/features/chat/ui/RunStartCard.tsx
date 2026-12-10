// A system run's opening, laid out (specs/034, Part 5): who started it, which playbook, for which item, and what the event was flagged with.
// The server sends the parts (`SessionMessage.start`); a server that predates them sends only the sentence, which is shown as it was. For a person who may read the team's
// mail it also names the message (`start.mail`: specs/034, Part 7): its words are the sender's, shown as plain text and said to be theirs.
import type { RunStartView } from "@/shared/api";
import { RunTags, tagsOf } from "./RunTags";

const caption = "text-[0.7rem] font-semibold tracking-wide text-muted uppercase";

/** When it came, in the reader's own locale and zone. A value that is no date is left out rather than shown as "Invalid Date". */
function received(iso: string | null | undefined): string {
  if (!iso) return "";
  const at = new Date(iso);
  return Number.isNaN(at.getTime()) ? "" : at.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

export function RunStartCard({ text, start }: { text: string; start: RunStartView | undefined }) {
  return (
    <div className="msg system run-start my-2 rounded-xl border border-line bg-surface px-3.5 py-2.5 text-sm text-ink-2 wrap-anywhere">
      <span className={`${caption} mb-0.5 block`}>Started by the pipeline</span>
      {start ? (
        <>
          <dl className="mt-1.5 grid grid-cols-[auto_1fr] items-baseline gap-x-3 gap-y-1.5">
            <dt className={caption}>Playbook</dt>
            <dd>
              <code className="run-start-playbook rounded-md bg-accent-soft px-1.5 py-0.5 font-mono text-[0.8rem] font-semibold text-accent">{start.playbook}</code>
            </dd>
            {start.mail && (
              <>
                <dt className={caption}>Mail</dt>
                <dd className="run-start-mail min-w-0">
                  <div className="run-start-subject font-medium text-ink">{start.mail.subject || "(no subject)"}</div>
                  <div className="run-start-sender text-xs text-ink-2">
                    from <span className="font-mono break-all">{start.mail.sender || "an unknown sender"}</span>
                    {received(start.mail.received_at) && <> · {received(start.mail.received_at)}</>}
                  </div>
                  <div className="text-[0.7rem] text-muted">Written by the sender, not by us.</div>
                </dd>
              </>
            )}
            <dt className={caption}>Item</dt>
            <dd>
              <code className="run-start-ref font-mono text-xs break-all text-ink-2">{start.reference}</code>
            </dd>
            {/* `routine` is no tag: a row that said nothing would only be a caption over empty space. */}
            {tagsOf(start.labels).length > 0 && (
              <>
                <dt className={caption}>Flagged</dt>
                <dd>
                  <RunTags labels={start.labels} size="md" />
                </dd>
              </>
            )}
          </dl>
          <p className="mt-2 text-[0.7rem] text-muted">The deployment's own pipeline began this run, not a person.</p>
        </>
      ) : (
        text
      )}
    </div>
  );
}
