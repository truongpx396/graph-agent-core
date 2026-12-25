import { useState } from "react";
import { type AppAccount, ApiError } from "@/shared/api";
import { button, cx, label, retryLine, skeleton } from "@/shared/lib/classes";
import { useApp } from "./queries";
import { go, listHash } from "./route";
import { ToolsList } from "./ToolsList";

// Past this a description is folded to two lines with "Read more" (a measure the page can know before it lays out).
const LONG_DESCRIPTION = 160;

function Accounts({ title, accounts }: { title: string; accounts: AppAccount[] }) {
  return (
    <div className="flex flex-col gap-1.5">
      <h4 className="text-xs font-semibold text-ink-2">{title}</h4>
      {accounts.length === 0 ? (
        <p className="text-xs text-muted">None yet.</p>
      ) : (
        <ul className="flex flex-col gap-1.5">
          {accounts.map((account) => (
            <li key={account.id} className="app-account flex flex-wrap items-center gap-2 rounded-lg border border-line bg-surface px-3 py-2 text-sm">
              <span className="font-medium">{account.name}</span>
              {account.in_use && <span className="text-xs font-semibold text-success">✓ In use</span>}
              {account.status === "needs_reconnect" && <span className="text-xs text-ink-2">Needs reconnecting</span>}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

/** One app: what it is, the person's accounts and the team's, and every tool it gives the agent. */
export function AppDetailPage({ appId, enabled }: { appId: string; enabled: boolean }) {
  const { data, isPending, isError, error, refetch } = useApp(appId, enabled);
  const [expanded, setExpanded] = useState(false);
  const notOffered = error instanceof ApiError && error.status === 404;
  const long = (data?.description.length ?? 0) > LONG_DESCRIPTION;
  return (
    <section id="appPage" aria-labelledby="appTitle" className="relative flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto pb-6">
      <button type="button" className="app-back w-fit cursor-pointer text-sm text-ink-2 hover:text-ink" onClick={() => go(listHash({ q: "", category: null, tab: "all" }))}>
        ‹ Apps
      </button>
      {isPending && enabled && <div className={cx(skeleton, "h-40")} aria-hidden />}
      {isError && (
        <p className={retryLine}>
          {notOffered ? (
            "This app is not offered here."
          ) : (
            <>
              Couldn't load the app ·{" "}
              <button type="button" className="cursor-pointer font-semibold text-accent" onClick={() => void refetch()}>
                Retry
              </button>
            </>
          )}
        </p>
      )}
      {data && (
        <>
          <header className="flex items-start gap-3">
            <img src={data.logo_url} alt="" className="size-12 shrink-0 rounded-xl bg-elevated p-2" />
            <div className="flex min-w-0 flex-1 flex-col gap-1">
              <h2 id="appTitle" className="text-lg font-semibold">
                {data.name}
              </h2>
              <p className={cx("app-description text-sm text-ink-2", long && !expanded && "line-clamp-2")}>{data.description}</p>
              {long && (
                <button type="button" className="app-read-more w-fit cursor-pointer text-xs font-semibold text-accent" onClick={() => setExpanded(!expanded)}>
                  {expanded ? "Read less" : "Read more"}
                </button>
              )}
            </div>
            {/* Connecting arrives with the next part of this feature; until then the button says so rather than doing nothing. */}
            <button type="button" className={cx(button, "app-connect shrink-0")} disabled title={data.configured ? "Connecting accounts is coming soon." : "An administrator has to finish setting this app up first."}>
              Connect account
            </button>
          </header>
          {!data.configured && <p className="app-not-set-up text-xs text-muted">Not set up: an administrator has to finish setting this app up before anyone can connect it.</p>}
          <div className="flex flex-col gap-3">
            <h3 className={label}>Connected accounts</h3>
            {data.scopes_allowed.includes("personal") && <Accounts title="Yours" accounts={data.accounts.yours} />}
            {data.scopes_allowed.includes("team") && <Accounts title="Team" accounts={data.accounts.team} />}
          </div>
          <ToolsList tools={data.tools} />
        </>
      )}
    </section>
  );
}
