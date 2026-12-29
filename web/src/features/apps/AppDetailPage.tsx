import { useState } from "react";
import { ApiError } from "@/shared/api";
import { cx, label, retryLine, skeleton } from "@/shared/lib/classes";
import { AccountsList } from "./AccountsList";
import { ChooseAccount } from "./ChooseAccount";
import { ConnectButton } from "./ConnectButton";
import { useApp } from "./queries";
import { disconnectedText, outcomeText } from "./outcome";
import { appHash, type ConnectOutcome, go, listHash, replace } from "./route";
import { ToolsList } from "./ToolsList";

// Past this a description is folded to two lines with "Read more" (a measure the page can know before it lays out).
const LONG_DESCRIPTION = 160;

/** One app: what it is, the person's accounts and the team's, and every tool it gives the agent. */
export function AppDetailPage({ appId, outcome, enabled }: { appId: string; outcome: ConnectOutcome; enabled: boolean }) {
  const { data, isPending, isError, error, refetch } = useApp(appId, enabled);
  const [expanded, setExpanded] = useState(false);
  const [disconnected, setDisconnected] = useState<string | null>(null);
  const notOffered = error instanceof ApiError && error.status === 404;
  const long = (data?.description.length ?? 0) > LONG_DESCRIPTION;
  const said = data ? outcomeText(outcome, data.name) : null;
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
            <ConnectButton app={data} />
          </header>
          {outcome && "choose" in outcome && outcome.app === data.id && (
            <ChooseAccount appId={data.id} choice={outcome.choose} enabled={enabled} onDone={() => replace(`${appHash(data.id)}?connected=${data.id}`)} />
          )}
          {said && (
            <output className={cx("app-outcome flex items-center gap-2 rounded-lg px-3 py-2 text-sm", said.failed ? "bg-danger-soft text-ink" : "bg-surface text-ink")}>
              <span className="flex-1">{said.text}</span>
              <button type="button" className="cursor-pointer text-xs font-semibold text-accent" onClick={() => replace(appHash(data.id))}>
                Dismiss
              </button>
            </output>
          )}
          {!data.configured && <p className="app-not-set-up text-xs text-muted">Not set up: an administrator has to finish setting this app up before anyone can connect it.</p>}
          {disconnected && <output className="app-disconnected rounded-lg bg-surface px-3 py-2 text-sm text-ink">{disconnected}</output>}
          <div className="flex flex-col gap-3">
            <h3 className={label}>Connected accounts</h3>
            {data.scopes_allowed.includes("personal") && (
              <AccountsList title="Yours" app={data} accounts={data.accounts.yours} canChange onDisconnected={(name, done) => setDisconnected(disconnectedText(name, data, done))} />
            )}
            {data.scopes_allowed.includes("team") && (
              <AccountsList title="Team" app={data} accounts={data.accounts.team} canChange={data.can_manage_team} share={data.can_manage_team} onDisconnected={(name, done) => setDisconnected(disconnectedText(name, data, done))} />
            )}
          </div>
          <ToolsList tools={data.tools} />
        </>
      )}
    </section>
  );
}
