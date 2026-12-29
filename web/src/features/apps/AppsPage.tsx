import { useEffect, useRef, useState } from "react";
import { chip, control, cx, retryLine, skeleton } from "@/shared/lib/classes";
import { AppCard } from "./AppCard";
import { useApps } from "./queries";
import { type AppsRoute, go, listHash, readRoute, replace, type Tab } from "./route";

const TABS: { tab: Tab; name: string }[] = [
  { tab: "all", name: "All" },
  { tab: "connected", name: "Connected" },
  { tab: "shared", name: "Shared" },
];

/** The catalog: the tabs with their counts, a search, the categories, and a card per app. */
export function AppsPage({ route, enabled }: { route: Extract<AppsRoute, { page: "list" }>; enabled: boolean }) {
  const [typed, setTyped] = useState(route.q);
  // The address keeps the search, so a reload or a shared link shows the same list. What the person types goes in once typing pauses (one request per
  // pause, not per letter); `written` is the last search this page put there, so an address that changed to anything else (back, a link) comes into
  // the box instead. Comparing the box with the address alone wrote the box's stale words over the address the back button had just restored.
  const [written, setWritten] = useState(route.q);
  const [seen, setSeen] = useState(route.q);
  if (route.q !== seen) {
    setSeen(route.q);
    if (route.q !== written) {
      setTyped(route.q);
      setWritten(route.q);
    }
  }
  const timer = useRef<number | undefined>(undefined);
  useEffect(() => () => window.clearTimeout(timer.current), []);
  const type = (value: string) => {
    setTyped(value);
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => {
      // Read when it fires: a tab or a category chosen while typing is in the address by then, and must be kept.
      const now = readRoute();
      if (now.page !== "list") return;
      setWritten(value.trim());
      replace(listHash({ ...now, q: value.trim() }));
    }, 250);
  };
  const { data, isPending, isError, refetch } = useApps({ q: route.q, category: route.category, tab: route.tab }, enabled);
  const to = (change: Partial<{ category: string | null; tab: Tab }>) => go(listHash({ ...route, ...change }));
  return (
    <section id="appsPage" aria-labelledby="appsTitle" className="relative flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto pb-6">
      <h2 id="appsTitle" className="text-base font-semibold">
        Apps
      </h2>
      <div className="flex flex-wrap items-center gap-2">
        <div role="tablist" aria-label="Which apps" className="flex items-center gap-1 rounded-lg bg-surface p-1">
          {TABS.map(({ tab, name }) => (
            <button
              key={tab}
              type="button"
              role="tab"
              aria-selected={route.tab === tab}
              className="apps-tab cursor-pointer rounded-md px-2.5 py-1 text-sm text-ink-2 aria-selected:bg-elevated aria-selected:font-semibold aria-selected:text-ink focus-visible:outline-2 focus-visible:outline-accent"
              onClick={() => to({ tab })}
            >
              {name}
              {data && <span className="ml-1.5 text-xs text-muted">{data.counts[tab]}</span>}
            </button>
          ))}
        </div>
        <input
          id="appsSearch"
          type="search"
          aria-label="Search apps"
          placeholder="Search apps…"
          maxLength={100}
          className={cx(control, "ml-auto w-56 phone:w-full")}
          value={typed}
          onChange={(event) => type(event.target.value)}
        />
      </div>
      {data && data.categories.length > 0 && (
        <div className="flex flex-wrap gap-1.5" aria-label="Categories">
          <button type="button" className={chip} aria-pressed={route.category === null} onClick={() => to({ category: null })}>
            Every category
          </button>
          {data.categories.map((category) => (
            <button
              key={category.id}
              type="button"
              className={cx(chip, "apps-category flex items-center gap-2 aria-pressed:border-accent aria-pressed:text-accent")}
              aria-pressed={route.category === category.id}
              onClick={() => to({ category: route.category === category.id ? null : category.id })}
            >
              {category.name}
              <span className="text-muted">{category.count}</span>
            </button>
          ))}
        </div>
      )}
      {isPending && enabled && <div className={cx(skeleton, "h-32")} aria-hidden />}
      {isError && (
        <p className={retryLine}>
          Couldn't load the apps ·{" "}
          <button type="button" className="cursor-pointer font-semibold text-accent" onClick={() => void refetch()}>
            Retry
          </button>
        </p>
      )}
      {data && data.apps.length === 0 && (
        <p className="apps-empty text-sm text-muted">
          {route.q || route.category || route.tab !== "all"
            ? "No app matches. Try other words, or every category."
            : "No apps are offered here yet. An administrator chooses which apps people can connect."}
        </p>
      )}
      {data && data.apps.length > 0 && (
        <ul className="grid grid-cols-2 gap-2 lg:grid-cols-3 phone:grid-cols-1">
          {data.apps.map((app) => (
            <AppCard key={app.id} app={app} />
          ))}
        </ul>
      )}
    </section>
  );
}
