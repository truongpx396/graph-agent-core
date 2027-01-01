// What several of the knowledge pages draw: a document's own words, the state of a list, and who reads a page.
import type { ReactNode } from "react";
import type { KnowledgePage } from "@/shared/api";
import { cx, retryLine, skeleton } from "@/shared/lib/classes";

export const count = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;
export const day = (iso: string) => new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
export const link = "cursor-pointer font-medium text-accent underline-offset-2 hover:underline focus-visible:outline-2 focus-visible:outline-accent";
export const card = "rounded-xl border border-line bg-surface p-3";

/** Whose assistants answer from it, in the page's words. */
export const readers = (domains: readonly string[] | null | undefined, names: Record<string, string>) => (domains?.length ? domains.map((id) => names[id] ?? id).join(", ") : "Every staff assistant");

/** The document's words, never the model's: always shown as a quotation, with its document's name. */
export function Quote({ title, words }: { title?: string | null | undefined; words: string }) {
  return (
    <figure className="knowledge-quote m-0 border-l-2 border-line-strong pl-2.5 text-xs text-ink-2">
      <blockquote className="m-0 break-words">“{words}”</blockquote>
      {title && <figcaption className="mt-0.5 text-muted">{title}</figcaption>}
    </figure>
  );
}

/** What a page needs from an editor, in words. Empty when nothing does. */
export function needs(page: KnowledgePage): string[] {
  const conflicts = page.conflicts ?? 0;
  const others = (page.waiting ?? 0) - conflicts;
  return [
    conflicts > 0 && `${count(conflicts, "contradiction", "contradictions")} to settle`,
    (page.gone ?? 0) > 0 && `${count(page.gone ?? 0, "line", "lines")} out of date`,
    others > 0 && `${others} to review`,
    page.unpublished_changes && page.published_version && "changes not published",
    (page.unsourced ?? 0) > 0 && `${count(page.unsourced ?? 0, "line", "lines")} with no document`,
  ].filter((words): words is string => Boolean(words));
}

export const Empty = ({ children }: { children: ReactNode }) => <p className="mt-6 text-center text-sm text-muted">{children}</p>;

/** A list that is loading, or could not. `children` once there is something to show. */
export function Loaded({ query, what, children }: { query: { isPending: boolean; isError: boolean; data?: unknown; error?: Error | null; refetch: () => unknown }; what: string; children: ReactNode }) {
  if (query.data !== undefined) return children;
  if (query.isPending) return <div className={cx(skeleton, "h-24")} aria-hidden />;
  return (
    <p className={retryLine}>
      Couldn't load {what} ·{" "}
      <button type="button" className={link} onClick={() => void query.refetch()}>
        Retry
      </button>
    </p>
  );
}

export const Failed = ({ error, doing }: { error: Error | null; doing: string }) =>
  error && (
    <p role="alert" className="text-xs text-danger">
      Couldn't {doing}: {error.message}
    </p>
  );
