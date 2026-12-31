// The pages, on every page, in groups by what a person comes for (CHANNEL_PATTERNS.md 221). It folds to its icons, and on a phone it is the top of the drawer.
// The ids `nav-<view>` and the class names of the counts are what the tests find it by.
import { cx, iconButton, navRow, navWords } from "@/shared/lib/classes";
import { Icon, type IconName } from "@/shared/ui/icons";
import { useLayout } from "./layout";
import type { View } from "./view";

interface Page {
  view: View;
  name: string;
  icon: IconName;
  /** Said once, on hover, where the name alone leaves a doubt. */
  about?: string;
}

const GROUPS: { name: string | null; pages: Page[] }[] = [
  { name: null, pages: [{ view: "chat", name: "Chat", icon: "chat" }] },
  {
    name: "Inbox",
    pages: [
      { view: "needs-you", name: "Needs you", icon: "inbox", about: "Actions waiting for your answer" },
      { view: "runs", name: "System runs", icon: "robot", about: "What the pipeline started, not a person" },
    ],
  },
  { name: "Knowledge", pages: [{ view: "knowledge", name: "Pages", icon: "book", about: "What your documents say, by topic, with their own words" }] },
  { name: "Finance", pages: [{ view: "controls", name: "Controls", icon: "ledger", about: "Payment holds, the last payment run and the bank lines" }] },
  {
    name: "Connections",
    pages: [
      { view: "apps", name: "Apps", icon: "apps", about: "The accounts an agent acts through" },
      { view: "connectors", name: "Slack notices", icon: "plug", about: "The Slack channels critical notices are sent to" },
    ],
  },
];

export interface Count {
  n: number;
  className: string;
  title: string;
}

/** `shown`: the pages this person has here. `counts`: what a page's name carries. `onPick`: a page was chosen. */
export function SideNav({ view, shown, counts, onPick }: { view: View; shown: (page: View) => boolean; counts: Partial<Record<View, Count>>; onPick: (page: View) => void }) {
  const folded = useLayout((state) => state.folded);
  const toggleNav = useLayout((state) => state.toggleNav);
  const closeDrawer = useLayout((state) => state.closeDrawer);
  const groups = GROUPS.map(({ name, pages }) => ({ name, pages: pages.filter((page) => shown(page.view)) })).filter((group) => group.pages.length > 0);
  return (
    <div className="relative flex flex-col gap-3 px-2 pt-3 desk:min-h-0 desk:overflow-x-hidden desk:overflow-y-auto">
      <div className="flex h-9 items-center gap-2 pl-2.5 desk:group-data-folded/nav:justify-center desk:group-data-folded/nav:pl-0">
        <span className="size-2.5 shrink-0 rounded-full bg-accent ring-3 ring-accent-soft desk:group-data-folded/nav:hidden" aria-hidden="true" />
        <span className="min-w-0 flex-1 truncate text-sm font-semibold tracking-tight desk:group-data-folded/nav:hidden">Graph Agent Core</span>
        <button type="button" id="navToggle" className={cx(iconButton, "phone:hidden")} title={folded ? "Show the page names" : "Show icons only"} aria-label="Page names" aria-pressed={!folded} onClick={toggleNav}>
          <Icon name="menu" label="" className="size-4" />
        </button>
        <button type="button" className={cx(iconButton, "desk:hidden")} aria-label="Close the menu" onClick={closeDrawer}>
          <Icon name="close" label="" className="size-5" />
        </button>
      </div>
      <nav aria-label="Pages" className="flex flex-col gap-3 phone:gap-0">
        {groups.map((group) => (
          <div key={group.name ?? "chat"} className="flex flex-col gap-0.5 desk:group-data-folded/nav:border-t desk:group-data-folded/nav:border-line desk:group-data-folded/nav:pt-2 desk:group-data-folded/nav:first:border-0">
            {group.name && <div className="px-2.5 pb-0.5 text-xs font-semibold text-muted phone:hidden desk:group-data-folded/nav:hidden">{group.name}</div>}
            {group.pages.map((page) => {
              const count = counts[page.view];
              return (
                <button
                  key={page.view}
                  type="button"
                  id={`nav-${page.view}`}
                  aria-current={page.view === view ? "page" : undefined}
                  // Folded, the count stands under the icon: laid over it, two digits hid the icon that says which page it is.
                  className={cx(navRow, "desk:group-data-folded/nav:flex-col desk:group-data-folded/nav:gap-0.5")}
                  title={page.about ? `${page.name}: ${page.about.charAt(0).toLowerCase()}${page.about.slice(1)}` : page.name}
                  onClick={() => onPick(page.view)}
                >
                  <Icon name={page.icon} label="" className="size-4" />
                  <span className={navWords}>{page.name}</span>
                  {count && count.n > 0 && (
                    <span
                      className={cx("rounded-full px-1.5 text-xs leading-4 font-bold", count.className)}
                      title={`${count.n} ${count.title}`}
                    >
                      {count.n}
                    </span>
                  )}
                </button>
              );
            })}
          </div>
        ))}
      </nav>
    </div>
  );
}
