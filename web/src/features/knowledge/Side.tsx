// The column beside what is open, as the conversations are beside the chat: find a page, and go from one to the next without leaving it. A phone has no room for it and shows the list as a page.
import { control, cx, label, navRow } from "@/shared/lib/classes";
import { hasWords } from "@/shared/lib/hasWords";
import { Icon } from "@/shared/ui/icons";
import { Found } from "./Found";
import { needs } from "./parts";
import { useKnowledge, usePages } from "./queries";
import { hashes, type KnowledgeRoute } from "./route";

export const TABS: { name: string; hash: string; holds: KnowledgeRoute["at"][]; editors?: true }[] = [
  { name: "Pages", hash: hashes.pages, holds: ["pages", "page", "new"] },
  { name: "Review", hash: hashes.review, holds: ["review", "drafts"], editors: true },
  { name: "Documents", hash: hashes.documents, holds: ["documents", "document", "changes"], editors: true },
  { name: "Map", hash: hashes.map, holds: ["map"] },
];

export function Search({ query, onSearch, className }: { query: string; onSearch: (query: string) => void; className?: string }) {
  return <input type="search" className={cx(control, "w-full", className)} placeholder="Search pages" aria-label="Search pages" autoComplete="off" value={query} onChange={(event) => onSearch(event.target.value)} />;
}

export function Side({ route, query, onSearch }: { route: KnowledgeRoute; query: string; onSearch: (query: string) => void }) {
  const pages = usePages(true).data?.pages ?? [];
  const { edits, waiting } = useKnowledge(true);
  const found = pages.filter((page) => hasWords(page.title, query.trim()));
  return (
    <aside id="knowledgeSide" aria-label="Knowledge pages" className="flex w-64 shrink-0 flex-col border-r border-line bg-sidebar pt-3 phone:hidden">
      <div className="px-3 pb-3">
        <Search query={query} onSearch={onSearch} />
      </div>
      <nav aria-label="Knowledge" className="flex flex-col gap-0.5 px-2 pb-2">
        {TABS.filter((tab) => edits || !tab.editors).map((tab) => (
          <a key={tab.name} href={tab.hash} aria-current={tab.holds.includes(route.at) && route.at !== "page" ? "page" : undefined} className={navRow}>
            <span className="flex-1">{tab.name === "Pages" ? "All pages" : tab.name}</span>
            {tab.name === "Review" && waiting > 0 && <span className="knowledge-waiting rounded-full bg-accent-soft px-1.5 text-xs text-accent">{waiting}</span>}
          </a>
        ))}
      </nav>
      <div className="flex items-center justify-between border-t border-line px-4.5 pt-3 pb-1">
        <h2 className={label}>Pages</h2>
        {edits && (
          <a href={hashes.new} title="Start a page" aria-label="Start a page" className="rounded-md p-1 text-ink-2 hover:bg-surface-hover focus-visible:outline-2 focus-visible:outline-accent">
            <Icon name="plus" label="" className="size-4" />
          </a>
        )}
      </div>
      <div className="relative min-h-0 flex-1 overflow-y-auto pb-3">
        <ul className="flex flex-col gap-0.5 px-2">
          {found.map((page) => (
            <li key={page.id}>
              <a href={hashes.page(page.id)} aria-current={route.at === "page" && route.id === page.id ? "page" : undefined} className={cx("knowledge-side-page", navRow)} title={[page.title, ...(edits ? needs(page) : [])].join(" · ")}>
                <span className="min-w-0 flex-1 truncate">{page.title}</span>
                {edits && !page.published_version && <span className="text-xs font-normal text-muted">Draft</span>}
              </a>
            </li>
          ))}
          {pages.length > 0 && found.length === 0 && <li className="px-2.5 py-2 text-xs text-muted">No page has “{query.trim()}” in its title.</li>}
        </ul>
        <Found typed={query} className="mt-3 border-t border-line px-4.5 pt-3" />
      </div>
    </aside>
  );
}
