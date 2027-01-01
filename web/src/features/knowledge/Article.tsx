// A page's lines as an article: under their documents' headings, each with the numbers of its sources as a footnote has them. A number opens the document's own words under the line, and
// from there the document itself. For an editor the same article carries what publishing would add or change.
import { type ReactNode, useState } from "react";
import type { KnowledgeLine } from "@/shared/api";
import { cx, label } from "@/shared/lib/classes";
import { useNow } from "@/shared/lib/useNow";
import { day, link, Quote } from "./parts";
import { hashes } from "./route";

type Source = NonNullable<KnowledgeLine["sources"]>[number];
interface Cited {
  n: number;
  title: string;
  document: string | null;
}

const quoted = (line: KnowledgeLine) => (line.sources ?? []).filter((source) => source.quote);
const keyOf = (source: Source) => source.document_id ?? source.title ?? "";

/** Each document once, numbered as it first appears. */
function citedIn(lines: readonly KnowledgeLine[]): Map<string, Cited> {
  const found = new Map<string, Cited>();
  for (const source of lines.flatMap(quoted)) {
    if (!found.has(keyOf(source))) found.set(keyOf(source), { n: found.size + 1, title: source.title ?? "A document", document: source.document_id ?? null });
  }
  return found;
}

/** Neighbours under one heading. */
function sectionsOf(lines: readonly KnowledgeLine[]): { heading: string | null; lines: KnowledgeLine[] }[] {
  const sections: { heading: string | null; lines: KnowledgeLine[] }[] = [];
  for (const line of lines) {
    const heading = line.section ?? null;
    const last = sections.at(-1);
    if (last && last.heading?.toLowerCase() === heading?.toLowerCase()) last.lines.push(line);
    else sections.push({ heading, lines: [line] });
  }
  return sections;
}

const small = "cursor-pointer rounded-full px-1.5 align-middle text-xs font-semibold focus-visible:outline-2 focus-visible:outline-accent";

/** The statement, with the titles of other pages in it as links to them. The server says which words those are. */
function linked(line: KnowledgeLine): ReactNode[] {
  const parts: ReactNode[] = [];
  let rest = line.statement;
  for (const { page_id: id, words } of line.mentions ?? []) {
    const at = rest.indexOf(words);
    if (at < 0) continue;
    parts.push(
      rest.slice(0, at),
      <a key={id} className="knowledge-mention" href={hashes.page(id)}>
        {words}
      </a>,
    );
    rest = rest.slice(at + words.length);
  }
  return [...parts, rest];
}

/** One function for every drawing: it runs when the line appears, not each time the page is drawn again. */
const show = (element: HTMLElement | null) => element?.scrollIntoView?.({ block: "center" });

function Entry({ line, cited, mark, chosen }: { line: KnowledgeLine; cited: Map<string, Cited>; mark: string | undefined; chosen: boolean }) {
  const now = useNow(3_600_000);
  const [shown, setShown] = useState<string | null>(null);
  const before = line.before ?? [];
  // A rule that starts later: what holds until then is not put behind a click.
  const ahead = Boolean(line.effective_on && new Date(line.effective_on).getTime() > now);
  const [earlier, setEarlier] = useState(ahead);
  const sources = quoted(line);
  return (
    <li ref={chosen ? show : undefined} aria-current={chosen ? "true" : undefined} className="knowledge-line break-words aria-[current=true]:rounded-sm aria-[current=true]:bg-accent-soft">
      {mark && <span className="mr-1.5 rounded-full bg-accent-soft px-1.5 text-xs font-semibold text-accent">{mark}</span>}
      {linked(line)}
      {[...new Set(sources.map(keyOf))].map((key) => (
        <button
          key={key}
          type="button"
          className={cx("knowledge-cite ml-1", small, shown === key ? "bg-accent text-accent-contrast" : "bg-surface text-accent hover:bg-surface-hover")}
          aria-expanded={shown === key}
          aria-label={`Source ${cited.get(key)?.n}: ${cited.get(key)?.title}`}
          title={cited.get(key)?.title}
          onClick={() => setShown(shown === key ? null : key)}
        >
          {cited.get(key)?.n}
        </button>
      ))}
      {before.length > 0 && (
        <button type="button" className={cx("knowledge-changed ml-1.5 bg-surface text-ink-2 hover:bg-surface-hover", small)} aria-expanded={earlier} title="What it said before" onClick={() => setEarlier(!earlier)}>
          {line.effective_on ? `${ahead ? "From" : "Since"} ${day(line.effective_on)}` : "Changed"}
        </button>
      )}
      {line.said_by && <span className="ml-1.5 text-xs text-muted">Stated by {line.said_by}. No document says this.</span>}
      {earlier &&
        before.map(({ statement }) => (
          <p key={statement} className="text-sm text-ink-2">
            {ahead && before.length === 1 ? `Until then: ${statement}` : <>Before: <s>{statement}</s></>}
          </p>
        ))}
      {sources
        .filter((source) => keyOf(source) === shown)
        .map((source) => (
          <div key={`${source.fact_id ?? ""}${source.quote ?? ""}`} className="my-1.5">
            <Quote title={source.title} words={source.quote ?? ""} />
            {source.document_id && (
              <a className={cx(link, "text-xs")} href={hashes.document(source.document_id, source.fact_id)}>
                Show it in the document
              </a>
            )}
          </div>
        ))}
    </li>
  );
}

export function Article({ lines, marks, chosen }: { lines: readonly KnowledgeLine[]; marks?: ReadonlyMap<string, string>; chosen?: string | null }) {
  const cited = citedIn(lines);
  const sections = sectionsOf(lines);
  return (
    <>
      <div className={cx("knowledge-lines markdown", marks && "knowledge-draft")}>
        {sections.map(({ heading, lines: here }) => (
          <section key={here[0]?.fact_id}>
            {/* One heading over everything says nothing the title does not. */}
            {heading && sections.length > 1 && <h3 className="mb-1.5">{heading}</h3>}
            <ul>
              {here.map((line) => (
                <Entry key={line.fact_id} line={line} cited={cited} mark={marks?.get(line.fact_id)} chosen={line.fact_id === chosen} />
              ))}
            </ul>
          </section>
        ))}
      </div>
      {cited.size > 0 && (
        <footer className="knowledge-sources border-t border-line pt-3 text-sm">
          <h3 className={label}>Sources</h3>
          <ol className="mt-1 flex flex-col gap-0.5">
            {[...cited].map(([key, { n, title, document }]) => (
              <li key={key} className="break-words text-ink-2">
                {n}.{" "}
                {document ? (
                  <a className={link} href={hashes.document(document)}>
                    {title}
                  </a>
                ) : (
                  title
                )}
              </li>
            ))}
          </ol>
        </footer>
      )}
    </>
  );
}
