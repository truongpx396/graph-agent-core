// The knowledge pages (specs/039; RETRIEVAL_AND_MODEL_PATTERNS.md 224 and 225), by the address's fragment. The ids and class names here and in the parts are what the tests find
// them by (web/README.md).
import { cx, label } from "@/shared/lib/classes";
import { DocumentChanges, DocumentsList } from "./Documents";
import { Drafts } from "./Drafts";
import { MapView } from "./MapView";
import { PagesList } from "./PagesList";
import { PageView } from "./PageView";
import { useKnowledge } from "./queries";
import { ReviewList } from "./ReviewList";
import { hashes, type KnowledgeRoute, useKnowledgeRoute } from "./route";
import { StartPage } from "./StartPage";

const TABS: { name: string; hash: string; holds: KnowledgeRoute["at"][]; editors?: true }[] = [
  { name: "Pages", hash: hashes.pages, holds: ["pages", "page", "new"] },
  { name: "Review", hash: hashes.review, holds: ["review", "drafts"], editors: true },
  { name: "Documents", hash: hashes.documents, holds: ["documents", "changes"], editors: true },
  { name: "Map", hash: hashes.map, holds: ["map"] },
];

function Shown({ route, names }: { route: KnowledgeRoute; names: Record<string, string> }) {
  switch (route.at) {
    case "page":
      return <PageView key={route.id} id={route.id} names={names} />;
    case "review":
      return <ReviewList />;
    case "documents":
      return <DocumentsList names={names} />;
    case "changes":
      return <DocumentChanges key={route.id} id={route.id} />;
    case "map":
      return <MapView around={route.around} />;
    case "new":
      return <StartPage key={`${route.title} ${route.question}`} title={route.title} question={route.question} names={names} />;
    case "drafts":
      return <Drafts key={route.threadId} threadId={route.threadId} />;
    default:
      return <PagesList names={names} />;
  }
}

export function KnowledgePages({ names }: { names: Record<string, string> }) {
  const route = useKnowledgeRoute();
  const { edits, waiting } = useKnowledge(true);
  return (
    <section id="knowledge" aria-label="Knowledge pages" className="relative flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto pb-6">
      <nav aria-label="Knowledge" className="flex shrink-0 gap-1 border-b border-line">
        {TABS.filter((tab) => edits || !tab.editors).map((tab) => (
          <a
            key={tab.name}
            href={tab.hash}
            aria-current={tab.holds.includes(route.at) ? "page" : undefined}
            className={cx(label, "border-b-2 border-transparent px-2.5 py-2 aria-[current=page]:border-accent aria-[current=page]:text-ink hover:text-ink focus-visible:outline-2 focus-visible:outline-accent phone:min-h-11")}
          >
            {tab.name}
            {tab.name === "Review" && waiting > 0 && <span className="knowledge-waiting ml-1.5 rounded-full bg-accent-soft px-1.5 text-accent">{waiting}</span>}
          </a>
        ))}
      </nav>
      <Shown route={route} names={names} />
    </section>
  );
}
