import { useState } from "react";
import { button, control, cx, label } from "@/shared/lib/classes";
import { Failed } from "./parts";
import { useStart } from "./queries";
import { hashes } from "./route";

const STAFF = "";

/** An empty page for a topic. The address may carry the title and the question it starts from, so a list of unanswered questions can link here. */
export function StartPage({ title: given, question: asked, names }: { title: string; question: string; names: Record<string, string> }) {
  const start = useStart();
  const [title, setTitle] = useState(given || asked.slice(0, 80));
  const [question, setQuestion] = useState(asked);
  const [reader, setReader] = useState(STAFF);
  return (
    <form
      className="flex flex-col gap-3"
      onSubmit={(event) => {
        event.preventDefault();
        start.mutate(
          { title: title.trim(), question: question.trim() || null, domains: reader === STAFF ? null : [reader] },
          { onSuccess: (page) => void (window.location.hash = hashes.page(page.id)) },
        );
      }}
    >
      <p className="text-sm text-ink-2">A page for one topic. It fills from the documents you upload, or from lines you state yourself.</p>
      <label className="flex flex-col gap-1">
        <span className={label}>Topic</span>
        <input className={control} required maxLength={80} value={title} onChange={(event) => setTitle(event.target.value)} />
      </label>
      <label className="flex flex-col gap-1">
        <span className={label}>The question people ask (optional)</span>
        <input className={control} maxLength={300} value={question} onChange={(event) => setQuestion(event.target.value)} />
      </label>
      <label className="flex flex-col gap-1">
        <span className={label}>Who reads it, and whose assistant answers from it</span>
        <select className={control} value={reader} onChange={(event) => setReader(event.target.value)}>
          <option value={STAFF}>Every staff assistant</option>
          {Object.entries(names).map(([id, name]) => (
            <option key={id} value={id}>
              {name}
            </option>
          ))}
        </select>
      </label>
      <button type="submit" className={cx(button, "self-start font-semibold")} disabled={start.isPending || title.trim() === ""}>
        Start the page
      </button>
      <Failed error={start.error} doing="start the page" />
    </form>
  );
}
