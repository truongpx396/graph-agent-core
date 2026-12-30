// A person's thumbs on one answer (RUNTIME_PATTERNS.md 129). It shows what the server accepted: a rating that could not be saved goes back.
import { type FormEvent, useState } from "react";
import { chip, control, cx } from "@/shared/lib/classes";
import { Icon } from "@/shared/ui/icons";
import { sendFeedback } from "../api";

export type RatingValue = "up" | "down";

const THUMBS = [
  { value: "up", icon: "thumbUp", name: "Good answer" },
  { value: "down", icon: "thumbDown", name: "Bad answer" },
] as const;

export function Rating({ threadId, messageId, initial }: { threadId: string; messageId: string; initial: RatingValue | null }) {
  const [rating, setRating] = useState(initial);
  const [commenting, setCommenting] = useState(false);
  const [comment, setComment] = useState("");
  const [outcome, setOutcome] = useState<"none" | "saving" | "saved" | "failed">("none");
  const saving = outcome === "saving";

  async function save(next: RatingValue, words: string): Promise<boolean> {
    const before = rating;
    setRating(next);
    setOutcome("saving");
    const saved = await sendFeedback({ thread_id: threadId, message_id: messageId, rating: next, ...(words ? { comment: words } : {}) })
      .then((response) => response.ok)
      .catch(() => false);
    if (!saved) setRating(before);
    setOutcome(saved ? "saved" : "failed");
    return saved;
  }

  function pick(next: RatingValue) {
    // The comment is for what went wrong. Pressing the thumb already chosen opens it again and sends nothing.
    setCommenting(next === "down");
    if (next !== rating) void save(next, "");
  }

  async function send(event: FormEvent) {
    event.preventDefault();
    if (await save("down", comment.trim())) {
      setCommenting(false);
      setComment("");
    }
  }

  return (
    <div className="rating mt-2">
      <div className="flex items-center gap-1">
        {THUMBS.map((thumb) => (
          <button
            key={thumb.value}
            type="button"
            aria-label={thumb.name}
            title={thumb.name}
            aria-pressed={rating === thumb.value}
            disabled={saving}
            onClick={() => pick(thumb.value)}
            className="cursor-pointer rounded-md p-1 text-muted hover:bg-surface-hover hover:text-ink focus-visible:outline-2 focus-visible:outline-accent aria-pressed:bg-accent-soft aria-pressed:text-accent aria-pressed:[&_svg]:fill-current disabled:cursor-default"
          >
            <Icon name={thumb.icon} label="" />
          </button>
        ))}
        <output className={cx("ml-1 text-xs", outcome === "failed" ? "text-danger" : "text-muted")}>
          {outcome === "saved" && "Saved"}
          {outcome === "failed" && "Couldn't save your rating. Try again."}
        </output>
      </div>
      {commenting && rating === "down" && (
        <form onSubmit={(event) => void send(event)} className="mt-1.5 flex flex-col gap-1.5">
          <textarea
            aria-label="What was wrong with this answer?"
            placeholder="What was wrong? (optional)"
            title="Kept with your rating, for the people who run this assistant"
            rows={2}
            maxLength={1000}
            value={comment}
            onChange={(event) => setComment(event.target.value)}
            className={cx(control, "w-full resize-y")}
          />
          <div className="flex gap-1.5">
            <button type="submit" className={chip} disabled={saving || !comment.trim()}>
              Send comment
            </button>
            <button type="button" className={chip} onClick={() => setCommenting(false)}>
              Close
            </button>
          </div>
        </form>
      )}
    </div>
  );
}
