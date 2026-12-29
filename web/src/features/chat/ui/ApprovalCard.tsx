// What is about to happen, in the server's words, and the two answers. The class names `approval` and `approval-question` are what the
// browser tests find it by (tests/live/).
//
// The shortcuts work only while the card itself has the focus, and the card never takes the focus: a person typing who presses Enter as a
// request appears must not have approved it.
//
// A person who may only read the team's conversation (`canDecide` false) is shown what is waiting, in the same words, and no way to answer it: the
// server refuses their answer (404), so the buttons were a promise the page could not keep. An approver is shown the same for a call that would act
// through somebody else's personal account, with whose it is: only that person may answer it (403 for anyone else, ACCESS_PATTERNS.md 205).
//
// What a call carries is laid out as labelled rows when the server sent them (`items[].fields`: a message, a reason, a description), each on its own lines as the writer
// wrote them, so what a person is asked to approve can be read, not decoded from one run-on sentence. A call with none shows the sentence, as before.
import type { KeyboardEvent } from "react";
import type { RunMail } from "@/shared/api";
import { button, cx } from "@/shared/lib/classes";
import { Icon, TIER_NAMES } from "@/shared/ui/icons";
import type { Approval } from "../model/entry";
import { someoneElses } from "../model/store";

interface ItemView {
  key: string;
  title: string;
  effect: string;
  fields: { label: string; value: string }[];
  tier: keyof typeof TIER_NAMES | null;
  target: string | null;
  visibleTo: string | null;
  reversible: boolean;
}

/** One row per call. A pause from an older server has no items: the cautious words, never the tool's name. */
function rows(approval: Approval): ItemView[] {
  return approval.calls.map((_call, index) => {
    const item = approval.items[index];
    return {
      key: item?.call_id ?? String(index),
      title: item?.title ?? "Run an action",
      effect: item?.effect ?? "Runs with the details below",
      fields: item?.fields ?? [],
      tier: item?.tier ?? null,
      target: item?.target ?? null,
      visibleTo: item?.visible_to ?? null,
      reversible: item?.reversible ?? false,
    };
  });
}

const caption = "text-[0.68rem] font-semibold tracking-wide text-muted uppercase";

function Item({ item }: { item: ItemView }) {
  return (
    <li className="approval-item py-2.5">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-semibold">{item.title}</span>
        {item.tier && (
          <span className="inline-flex items-center gap-1 rounded-full border border-line px-2 py-0.5 text-[0.68rem] text-ink-2">
            <Icon name={item.tier} label="" className="size-3" />
            {TIER_NAMES[item.tier]}
          </span>
        )}
      </div>
      {item.fields.length > 0 ? (
        <dl className="approval-fields mt-1.5 grid grid-cols-[auto_1fr] items-baseline gap-x-3 gap-y-1.5 text-sm">
          {item.fields.map((field) => (
            <div key={field.label} className="contents">
              <dt className={caption}>{field.label}</dt>
              {/* The writer's own line breaks, never markup: a value is text. */}
              <dd className="approval-field-value min-w-0 whitespace-pre-line text-ink-2 wrap-anywhere">{field.value}</dd>
            </div>
          ))}
        </dl>
      ) : (
        <p className="mt-0.5 text-sm text-ink-2">{item.effect}</p>
      )}
      <p className="approval-where mt-1.5 flex flex-wrap items-center gap-x-1.5 gap-y-1 text-xs text-muted">
        {item.target && <span>{item.target}</span>}
        {item.visibleTo && <span>· Seen by {item.visibleTo}</span>}
        <span className={cx("rounded-full border px-1.5 text-[0.65rem] leading-4", item.reversible ? "border-line" : "border-warning bg-warning-soft font-semibold text-warning")}>
          {item.reversible ? "Can be undone" : "Can't be undone"}
        </span>
      </p>
    </li>
  );
}

/** Which mail the run is about, for a pause in a system run the person may read the mail of: the subject says more than the reference the words may still carry. */
function About({ mail }: { mail: RunMail }) {
  return (
    <p className="approval-about mb-1 text-xs text-muted wrap-anywhere">
      About the mail <span className="font-medium text-ink-2">{mail.subject ? `“${mail.subject}”` : "(no subject)"}</span>
      {mail.sender && <> from <span className="font-mono">{mail.sender}</span></>}
    </p>
  );
}

export function ApprovalCard({
  approval,
  onDecide,
  canDecide: mayAnswer = true,
  mail = null,
}: {
  approval: Approval;
  onDecide: (approved: boolean) => void;
  canDecide?: boolean;
  /** The mail the conversation's run is about, when its start card names one. */
  mail?: RunMail | null;
}) {
  const owner = someoneElses(approval);
  const canDecide = mayAnswer && owner === null;
  const onKeyDown = (event: KeyboardEvent) => {
    if (!canDecide) return;
    if (event.key === "Escape") {
      event.preventDefault();
      onDecide(false);
    } else if (event.key === "Enter" && event.target === event.currentTarget && !event.repeat) {
      event.preventDefault();
      onDecide(true);
    }
  };
  const items = rows(approval);
  return (
    // The shortcuts are an extra: both answers are ordinary buttons.
    // oxlint-disable-next-line jsx-a11y/no-noninteractive-element-interactions
    <section
      // oxlint-disable-next-line jsx-a11y/no-noninteractive-tabindex
      tabIndex={0}
      aria-labelledby="approvalQuestion"
      className="approval group relative mb-2 max-h-[45vh] shrink-0 overflow-y-auto rounded-xl border border-line-strong bg-elevated px-3.5 py-2.5 shadow-card focus-visible:outline-2 focus-visible:outline-accent"
      onKeyDown={onKeyDown}
    >
      <h2 id="approvalQuestion" className="approval-question text-xs font-semibold text-muted">
        {canDecide
          ? items.length === 1
            ? "Approve this action?"
            : `Approve these ${items.length} actions?`
          : `${items.length === 1 ? "This action is" : `These ${items.length} actions are`} waiting for ${owner === null ? "an approver" : `the owner of ${owner}`}`}
      </h2>
      {mail && <About mail={mail} />}
      <ul className="divide-y divide-line">
        {items.map((item) => (
          <Item key={item.key} item={item} />
        ))}
      </ul>
      <details className="approval-details mb-2 text-xs text-muted">
        <summary className="cursor-pointer">Technical details</summary>
        {approval.calls.map((call, index) => (
          // Two calls can be alike in every way, and the list never changes.
          // oxlint-disable-next-line react/no-array-index-key
          <pre key={index} className="mt-1 overflow-x-auto rounded-lg bg-surface p-2">
            {call.name} {JSON.stringify(call.args, null, 2)}
          </pre>
        ))}
      </details>
      {canDecide ? (
        <div className="flex flex-wrap items-center gap-2">
          <button type="button" className="cursor-pointer rounded-lg bg-accent px-3.5 py-1.5 text-sm font-semibold text-accent-contrast hover:bg-accent-hover" onClick={() => onDecide(true)}>
            Approve
          </button>
          <button type="button" className={cx(button, "px-3.5")} onClick={() => onDecide(false)}>
            Decline
          </button>
          <span className="ml-auto hidden text-[0.7rem] text-muted group-focus:inline">⏎ approve · esc decline</span>
        </div>
      ) : (
        <p className="approval-read-only text-xs text-muted">
          {owner === null ? "Only the team's approvers can answer it." : `Only the owner of ${owner} can answer it, because it would act through their account.`}
        </p>
      )}
    </section>
  );
}
