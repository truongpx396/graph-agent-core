import { useSyncExternalStore } from "react";

// Where in the knowledge pages the person is, in the address's fragment like every page here (app/view.ts): so a page can be linked to (an answer's source is such a link),
// and the back button works. An id the server did not make is not one: it goes into a request's path.
export type KnowledgeRoute =
  | { at: "pages" }
  | { at: "page"; id: string; editing: boolean; line: string | null }
  | { at: "review" }
  | { at: "documents" }
  | { at: "document"; id: string; quote: string | null }
  | { at: "changes"; id: string }
  | { at: "map"; around: string | null }
  | { at: "new"; title: string; question: string }
  | { at: "drafts"; threadId: string };

const ID = /^[\w-]{1,64}$/;

export function readRoute(hash: string): KnowledgeRoute {
  const [path = "", query = ""] = hash.replace(/^#\/knowledge\/?/, "").split("?");
  const [part = "", raw = "", more = ""] = path.split("/");
  const params = new URLSearchParams(query);
  const named = (key: string) => ID.exec(params.get(key) ?? "")?.[0] ?? null;
  if (part === "pages" && ID.test(raw)) return { at: "page", id: raw, editing: more === "edit", line: named("line") };
  if (part === "documents" && ID.test(raw)) return more === "changes" ? { at: "changes", id: raw } : { at: "document", id: raw, quote: named("quote") };
  if (part === "documents") return { at: "documents" };
  if (part === "map") return { at: "map", around: named("around") };
  if (part === "new") return { at: "new", title: params.get("title") ?? "", question: params.get("question") ?? "" };
  if (part === "drafts" && raw) {
    try {
      return { at: "drafts", threadId: decodeURIComponent(raw) };
    } catch {
      return { at: "pages" }; // not an address this page wrote
    }
  }
  return part === "review" ? { at: "review" } : { at: "pages" };
}

export const hashes = {
  pages: "#/knowledge",
  review: "#/knowledge/review",
  documents: "#/knowledge/documents",
  map: "#/knowledge/map",
  new: "#/knowledge/new",
  /** A page; with a line, at that line. */
  page: (id: string, line?: string) => `#/knowledge/pages/${id}${line ? `?line=${line}` : ""}`,
  edit: (id: string) => `#/knowledge/pages/${id}/edit`,
  /** The document's text; with a quote, at the sentence a page took it from. */
  document: (id: string, quote?: string | null) => `#/knowledge/documents/${id}${quote ? `?quote=${quote}` : ""}`,
  changes: (id: string) => `#/knowledge/documents/${id}/changes`,
  around: (id: string) => `#/knowledge/map?around=${id}`,
  drafts: (threadId: string) => `#/knowledge/drafts/${encodeURIComponent(threadId)}`,
};

const subscribe = (notify: () => void) => {
  window.addEventListener("hashchange", notify);
  return () => window.removeEventListener("hashchange", notify);
};

export function useKnowledgeRoute(): KnowledgeRoute {
  const hash = useSyncExternalStore(subscribe, () => window.location.hash, () => "");
  return readRoute(hash);
}
