// The knowledge pages (specs/039; RETRIEVAL_AND_MODEL_PATTERNS.md 224 and 225), by the address's fragment. The ids and class names here and in the parts are what the tests find
// them by (web/README.md).
import { useState } from "react";
import { cx, label } from "@/shared/lib/classes";
import { DocumentChanges, DocumentsList } from "./Documents";
import { DocumentView } from "./DocumentView";
import { Drafts } from "./Drafts";
import { MapView } from "./MapView";
import { PagesList } from "./PagesList";
import { PageView } from "./PageView";
import { useKnowledge } from "./queries";
import { ReviewList } from "./ReviewList";
import { type KnowledgeRoute, useKnowledgeRoute } from "./route";
import { Side, TABS } from "./Side";
import { StartPage } from "./StartPage";

function Shown({ route, names, query, onSearch }: { route: KnowledgeRoute; names: Record<string, string>; query: string; onSearch: (query: string) => void }) {
  switch (route.at) {
    case "page":
      return <PageView key={route.id} id={route.id} editing={route.editing} line={route.line} names={names} />;
    case "review":
      return <ReviewList />;
    case "documents":
      return <DocumentsList names={names} />;
    case "document":
      return <DocumentView key={route.id} id={route.id} quote={route.quote} names={names} />;
    case "changes":
      return <DocumentChanges key={route.id} id={route.id} />;
    case "map":
      return <MapView around={route.around} />;
    case "new":
      return <StartPage key={`${route.title} ${route.question}`} title={route.title} question={route.question} names={names} />;
    case "drafts":
      return <Drafts key={route.threadId} threadId={route.threadId} />;
    default:
      return <PagesList names={names} query={query} onSearch={onSearch} />;
  }
}

export function KnowledgePages({ names }: { names: Record<string, string> }) {
  const route = useKnowledgeRoute();
  const [query, setQuery] = useState("");
  const { edits, waiting } = useKnowledge(true);
  return (
    <section id="knowledge" aria-label="Knowledge" className="flex min-h-0 flex-1">
      <Side route={route} query={query} onSearch={setQuery} />
      {/* A key of its own for each thing that is open, so the next one starts at its top. */}
      <div key={"id" in route ? `${route.at} ${route.id}` : route.at} className="relative min-w-0 flex-1 overflow-y-auto desk:px-8 desk:pt-6 pb-10">
        <nav aria-label="Knowledge" className="mb-4 flex gap-1 border-b border-line desk:hidden">
          {TABS.filter((tab) => edits || !tab.editors).map((tab) => (
            <a
              key={tab.name}
              href={tab.hash}
              aria-current={tab.holds.includes(route.at) ? "page" : undefined}
              className={cx(label, "min-h-11 border-b-2 border-transparent px-2.5 py-3 aria-[current=page]:border-accent aria-[current=page]:text-ink focus-visible:outline-2 focus-visible:outline-accent")}
            >
              {tab.name}
              {tab.name === "Review" && waiting > 0 && ` (${waiting})`}
            </a>
          ))}
        </nav>
        <div className={cx("mx-auto flex flex-col gap-4", route.at === "map" ? "max-w-5xl" : "max-w-3xl")}>
          <Shown route={route} names={names} query={query} onSearch={setQuery} />
        </div>
      </div>
    </section>
  );
}
