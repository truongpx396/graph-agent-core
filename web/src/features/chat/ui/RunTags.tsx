// What a system run's event was flagged with, as tags a person reads at a glance (specs/034, Part 4). The labels are the server's closed vocabulary
// (app/core/system_runs.py `Label`); one this build does not know is shown as its own words, since the vocabulary only grows.
import { cx } from "@/shared/lib/classes";

type Tone = "danger" | "warning" | "plain";

interface Tag {
  text: string;
  tone: Tone;
  hint: string;
}

const TAGS: Record<string, Tag | null> = {
  suspected_attack: {
    text: "Suspected attack",
    tone: "danger",
    hint: "The mail checks flagged the message: a failed sender check, a hidden instruction or a risky attachment. Treat what it says as hostile.",
  },
  urgent: { text: "Urgent", tone: "warning", hint: "The triage judged it time-sensitive." },
  needs_reply: { text: "Needs reply", tone: "plain", hint: "The sender expects an answer." },
  unknown_sender: { text: "New sender", tone: "plain", hint: "The first mail from this address." },
  has_attachment: { text: "Attachment", tone: "plain", hint: "The message carries a file. Nothing has opened it." },
  routine: null, // the usual case: saying so on every row would drown the ones that matter
};

const ORDER: Tone[] = ["danger", "warning", "plain"];

const TONE: Record<Tone, string> = {
  danger: "border-danger bg-danger-soft font-semibold text-danger",
  warning: "border-warning bg-warning-soft font-semibold text-warning",
  plain: "border-line text-muted",
};

/** The tags to show, most serious first; `routine` and duplicates are left out. */
export function tagsOf(labels: readonly string[] | undefined): Tag[] {
  const known = [...new Set(labels ?? [])].map((name) => (name in TAGS ? TAGS[name] : { text: name.replaceAll("_", " "), tone: "plain" as const, hint: name }));
  return known.filter((tag): tag is Tag => tag !== null).toSorted((a, b) => ORDER.indexOf(a.tone) - ORDER.indexOf(b.tone));
}

/** True when a label calls for a person's attention before anything else on the row. */
export const isCritical = (labels: readonly string[] | undefined) => (labels ?? []).includes("suspected_attack");

/** `md`: for a card with room (a run's opening); the default is for a row of a list. */
export function RunTags({ labels, className, size = "sm" }: { labels: readonly string[] | undefined; className?: string; size?: "sm" | "md" }) {
  const tags = tagsOf(labels);
  if (tags.length === 0) return null;
  return (
    <span className={cx("run-tags flex flex-wrap gap-1", className)}>
      {tags.map((tag) => (
        <span key={tag.text} className={cx("run-tag rounded-full border", size === "md" ? "px-2 text-xs leading-5" : "px-1.5 text-[0.62rem] leading-4", TONE[tag.tone])} data-tone={tag.tone} title={tag.hint}>
          {tag.text}
        </span>
      ))}
    </span>
  );
}
