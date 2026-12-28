import { useState } from "react";
import type { AppAccount, AppDetail } from "@/shared/api";
import { button, control, cx } from "@/shared/lib/classes";
import { ago } from "./ago";
import { type Disconnected, useManageAccount } from "./queries";
import { appHash } from "./route";

const NAME_MAX = 60;
const item = "w-full cursor-pointer rounded-lg px-3 py-2 text-left text-sm hover:bg-surface-hover disabled:cursor-default disabled:opacity-50";

/** One account. `canChange` is the server's word: the person's own always, the team's for whoever may manage it. */
export function AccountRow({ app, account, canChange, onDisconnected }: { app: AppDetail; account: AppAccount; canChange: boolean; onDisconnected: (name: string, done: Disconnected) => void }) {
  const manage = useManageAccount(app.id);
  const [open, setOpen] = useState<"menu" | "rename" | "disconnect" | null>(null);
  const [name, setName] = useState("");
  const close = () => setOpen(null);
  const failed = manage.change.error ?? manage.reconnect.error ?? manage.disconnect.error;
  const busy = manage.change.isPending || manage.reconnect.isPending || manage.disconnect.isPending;
  const rename = () => {
    setName(account.name);
    setOpen("rename");
  };
  return (
    <li className="app-account relative flex flex-wrap items-center gap-2 rounded-lg border border-line bg-surface px-3 py-2 text-sm">
      {open === "rename" ? (
        <form
          className="flex flex-1 flex-wrap items-center gap-2"
          onSubmit={(event) => {
            event.preventDefault();
            manage.change.mutate({ id: account.id, label: name.trim() }, { onSuccess: close });
          }}
        >
          <input aria-label={`New name for ${account.name}`} className={cx(control, "min-w-0 flex-1")} maxLength={NAME_MAX} required value={name} onChange={(event) => setName(event.target.value)} />
          <button type="submit" className={button} disabled={busy || name.trim() === ""}>
            Save
          </button>
          <button type="button" className={button} onClick={close}>
            Cancel
          </button>
        </form>
      ) : (
        <>
          <span className="font-medium">{account.name}</span>
          {account.account !== account.name && <span className="app-account-real text-xs text-muted">{account.account}</span>}
          {canChange && (
            <button type="button" className="app-rename cursor-pointer text-muted hover:text-ink" aria-label={`Rename ${account.name}`} title="Rename" onClick={rename}>
              ✎
            </button>
          )}
          {account.in_use && <span className="text-xs font-semibold text-success">✓ In use</span>}
          {account.status === "needs_reconnect" && <span className="app-reconnect text-xs text-ink-2">Reconnect needed</span>}
          <span className="ml-auto text-xs text-muted" title={account.connected_at}>
            {account.last_used_at ? `Used ${ago(account.last_used_at)}` : `Connected ${ago(account.connected_at)}`}
          </span>
          {canChange && (
            <button
              type="button"
              className="app-account-menu cursor-pointer px-1 text-muted hover:text-ink"
              aria-label={`More for ${account.name}`}
              aria-haspopup="menu"
              aria-expanded={open === "menu"}
              onClick={() => setOpen(open === "menu" ? null : "menu")}
            >
              ⋯
            </button>
          )}
        </>
      )}
      {/* Google's page starts with every box unticked, and it comes back as "connected" whatever was left out. */}
      {account.blocked_tools.length > 0 && account.status === "active" && (
        <p className="app-account-partial basis-full text-xs text-ink-2">
          Not everything was allowed, so the agent can't use: {account.blocked_tools.join(", ")}.
          {canChange && app.method === "oauth2" && " Reconnect and allow every item to fix it."}
        </p>
      )}
      {open === "menu" && (
        <ul role="menu" className="absolute top-full right-0 z-10 mt-1 w-52 rounded-xl border border-line bg-elevated p-1 shadow-lg">
          {!account.in_use && (
            <li role="none">
              <button type="button" role="menuitem" className={item} disabled={busy} onClick={() => manage.change.mutate({ id: account.id, in_use: true }, { onSettled: close })}>
                Use this one
              </button>
            </li>
          )}
          {/* A pasted secret has no sign-in to repeat: connecting it again with a new one restores this same row. */}
          {app.method === "oauth2" && (
            <li role="none">
              <button type="button" role="menuitem" className={item} disabled={busy || !app.configured} onClick={() => manage.reconnect.mutate({ id: account.id, return_to: `/${appHash(app.id)}` }, { onSettled: close })}>
                Reconnect
              </button>
            </li>
          )}
          <li role="none">
            <button type="button" role="menuitem" className={cx(item, "text-danger")} disabled={busy} onClick={() => setOpen("disconnect")}>
              Disconnect
            </button>
          </li>
        </ul>
      )}
      {open === "disconnect" && (
        <div className="app-disconnect-confirm flex basis-full flex-wrap items-center gap-2 border-t border-line pt-2">
          <p className="flex-1 text-xs text-ink-2">
            Disconnect {account.account === account.name ? account.name : `${account.name} (${account.account})`} from {app.name}? The agent loses access to it{canChange && app.accounts.team.includes(account) ? ", for everyone on the team" : ""}.
          </p>
          <button
            type="button"
            className={cx(button, "text-danger")}
            disabled={busy}
            onClick={() => manage.disconnect.mutate(account.id, { onSuccess: (done) => onDisconnected(account.name, done) })}
          >
            {manage.disconnect.isPending ? "Disconnecting…" : `Disconnect ${account.name}`}
          </button>
          <button type="button" className={button} onClick={close}>
            Keep it
          </button>
        </div>
      )}
      {failed && <p className="app-account-error basis-full text-xs text-danger">{failed.message}</p>}
    </li>
  );
}
