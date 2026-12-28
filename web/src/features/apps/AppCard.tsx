import type { AppSummary } from "@/shared/api";
import { cx } from "@/shared/lib/classes";
import { appHash, go } from "./route";

/** One app in the catalog: what it is, how many tools it gives the agent, and how many of the person's accounts (and the team's) it has. */
export function AppCard({ app }: { app: AppSummary }) {
  return (
    <li>
      <button
        type="button"
        className="app-card flex w-full cursor-pointer items-center gap-3 rounded-xl border border-line bg-surface p-3 text-left transition-colors hover:border-line-strong hover:bg-surface-hover focus-visible:outline-2 focus-visible:outline-accent"
        aria-label={[app.name, `${app.tool_count} ${app.tool_count === 1 ? "tool" : "tools"}`, app.active_connections > 0 && `${app.active_connections} active`, !app.configured && "not set up"].filter(Boolean).join(", ")}
        onClick={() => go(appHash(app.id))}
      >
        <img src={app.logo_url} alt="" className="size-10 shrink-0 rounded-lg bg-elevated p-1.5" />
        <span className="flex min-w-0 flex-1 flex-col gap-0.5">
          <span className="truncate font-semibold">{app.name}</span>
          <span className="flex flex-wrap items-center gap-x-2 text-xs text-muted">
            <span className="app-tool-count">
              {app.tool_count} {app.tool_count === 1 ? "tool" : "tools"}
            </span>
            {app.active_connections > 0 && <span className={cx("app-active font-semibold text-success")}>{app.active_connections} Active</span>}
            {!app.configured && (
              <span className="app-not-set-up rounded-full bg-surface-hover px-2 text-[0.7rem] text-ink-2" title="An administrator has to finish setting this app up before anyone can connect it.">
                Not set up
              </span>
            )}
          </span>
        </span>
      </button>
    </li>
  );
}
