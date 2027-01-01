// A document to read: its text as headings, paragraphs, lists and tables again, with the sentences published pages quote marked. A quote's own address opens the document at it.
import { Fragment, type ReactNode } from "react";
import type { KnowledgeBlock, KnowledgeDocumentText } from "@/shared/api";
import { count, day, Empty, link, Loaded, readers } from "./parts";
import { useDocument } from "./queries";
import { hashes } from "./route";

const MARKS = /\*\*(.+?)\*\*|__(.+?)__|`([^`]+)`|!?\[([^\]]*)\]\([^)\s]*\)/g;

/** Bold, code and the words of a link. Nothing else is read as Markdown and no address is followed: a document is not ours, and a picture in it would be fetched from wherever it says. */
export function inline(text: string): ReactNode[] {
  const parts: ReactNode[] = [];
  let from = 0;
  for (const match of text.matchAll(MARKS)) {
    const [whole, stars, lines, code, words] = match;
    parts.push(text.slice(from, match.index), code === undefined ? stars === undefined && lines === undefined ? words : <strong key={match.index}>{stars ?? lines}</strong> : <code key={match.index}>{code}</code>);
    from = match.index + whole.length;
  }
  return [...parts, text.slice(from)];
}

/** The items of one list, and the rows of one table, together. */
export function together(blocks: readonly KnowledgeBlock[]): KnowledgeBlock[][] {
  const groups: KnowledgeBlock[][] = [];
  for (const block of blocks) {
    const last = groups.at(-1);
    if (last?.[0]?.kind === block.kind && block.kind !== "text" && block.kind !== "heading") last.push(block);
    else groups.push([block]);
  }
  return groups;
}

const cells = (row: string) => row.replace(/^\||\|$/g, "").split("|").map((cell, column) => ({ name: `column ${column}`, words: inline(cell.trim()) }));
/** One function for every drawing, so that it runs when the sentence appears and not each time the page is drawn again. */
const show = (element: HTMLElement | null) => element?.scrollIntoView?.({ block: "center" });

function Text({ doc, names, chosen }: { doc: KnowledgeDocumentText; names: Record<string, string>; chosen: string | null }) {
  const quotes = doc.quotes ?? [];
  const at = quotes.find((quote) => quote.fact_id === chosen);
  const marked = (n: number, words: ReactNode) => {
    const here = quotes.filter((quote) => quote.first <= n && n <= quote.last);
    const one = here.find((quote) => quote === at) ?? here[0];
    if (!one) return words;
    return (
      <a ref={one === at && n === one.first ? show : undefined} href={hashes.page(one.page_id)} className="document-quote" aria-current={one === at ? "true" : undefined} title={`On the page ${[...new Set(here.map((quote) => quote.page_title))].join(", ")}`}>
        {words}
      </a>
    );
  };
  const words = (block: KnowledgeBlock) =>
    block.sentences.map((sentence, i) => (
      // oxlint-disable-next-line react/no-array-index-key -- a sentence's number in the document is its name
      <Fragment key={block.first + i}>
        {i > 0 && " "}
        {marked(block.first + i, inline(sentence))}
      </Fragment>
    ));
  const drawn = (group: KnowledgeBlock[]) => {
    const [first] = group;
    if (!first) return null;
    if (first.kind === "heading") {
      const Heading = `h${Math.min((first.level ?? 1) + 1, 6)}` as "h2";
      return <Heading>{words(first)}</Heading>;
    }
    if (first.kind === "text") return <p>{words(first)}</p>;
    if (first.kind === "row") {
      const row = (block: KnowledgeBlock, Cell: "th" | "td") => (
        <tr key={block.first}>
          {cells(block.sentences[0] ?? "").map((cell) => (
            <Cell key={cell.name}>{marked(block.first, cell.words)}</Cell>
          ))}
        </tr>
      );
      return (
        <table>
          <thead>{row(first, "th")}</thead>
          <tbody>{group.slice(1).map((block) => row(block, "td"))}</tbody>
        </table>
      );
    }
    // A numbered item keeps the number it was written with, so the list draws none.
    return (
      <ul style={first.kind === "number" ? { listStyle: "none", paddingLeft: 0 } : undefined}>
        {group.map((block) => (
          <li key={block.first}>{words(block)}</li>
        ))}
      </ul>
    );
  };
  const pages = [...new Map(quotes.map((quote) => [quote.page_id, quote.page_title]))];
  return (
    <article className="knowledge-text flex flex-col gap-5">
      <header className="flex flex-col gap-1.5 border-b border-line pb-4">
        <h2 className="text-2xl font-semibold tracking-tight break-words">{doc.title}</h2>
        <p className="text-xs text-muted">
          {doc.queued_at && `Uploaded ${day(doc.queued_at)} · `}
          {readers(doc.domains, names)}
          {doc.can_edit && (
            <>
              {" · "}
              <a className={link} href={hashes.changes(doc.id)}>
                What it changes
              </a>
            </>
          )}
        </p>
        {pages.length > 0 && (
          <p className="text-sm text-ink-2">
            The marked sentences are on{" "}
            {pages.map(([id, title], i) => (
              <Fragment key={id}>
                {i > 0 && ", "}
                <a className={link} href={hashes.page(id)}>
                  {title}
                </a>
              </Fragment>
            ))}
            .
          </p>
        )}
        {chosen && !at && <p className="text-sm text-ink-2">That sentence is no longer in this document, or no longer on a page.</p>}
      </header>
      <div className="markdown break-words">
        {together(doc.blocks ?? []).map((group) => (
          <Fragment key={group[0]?.first}>{drawn(group)}</Fragment>
        ))}
      </div>
      {(doc.unread ?? 0) > 0 && <p className="text-sm text-muted">The last {count(doc.unread ?? 0, "sentence is", "sentences are")} not shown: the document is too long.</p>}
    </article>
  );
}

export function DocumentView({ id, quote, names }: { id: string; quote: string | null; names: Record<string, string> }) {
  const query = useDocument(id);
  if (query.isError && !query.data && "status" in query.error && query.error.status === 404) return <Empty>This document does not exist, or is not yours to read.</Empty>;
  return (
    <Loaded query={query} what="the document">
      {query.data && <Text key={quote} doc={query.data} names={names} chosen={quote} />}
    </Loaded>
  );
}
