import { useState } from "react";
import type { AppDetail } from "@/shared/api";
import { button, control, cx } from "@/shared/lib/classes";
import { useConnect } from "./queries";
import { appHash } from "./route";

type Scope = "personal" | "team";

const SCOPES: { scope: Scope; name: string; line: string }[] = [
  { scope: "personal", name: "For you", line: "Only you can use this connection" },
  { scope: "team", name: "For your team", line: "Teammates without their own connection can use it" },
];

/** Why this person cannot connect for a scope the app allows, or null when they can. One the app does not allow is not offered at all. */
function blocked(app: AppDetail, scope: Scope): string | null {
  if (scope === "team" && !app.can_manage_team) return "Only the people your administrator named can connect an account for the team.";
  return null;
}

/** Connect an account: the button connects for the default scope, its menu picks one. A sign-in app goes to the provider; a secret app asks for it here.
 * `share` is the same thing as one small button that connects for the team, beside the team's accounts. */
export function ConnectButton({ app, share = false }: { app: AppDetail; share?: boolean }) {
  const connect = useConnect(app.id);
  const [menu, setMenu] = useState(false);
  const [asking, setAsking] = useState<Scope | null>(null);
  const [secret, setSecret] = useState("");
  const hasAccounts = app.accounts.yours.length + app.accounts.team.length > 0;
  const preferred: Scope = app.scopes_allowed.includes("personal") ? "personal" : "team";
  const start = (scope: Scope) => {
    setMenu(false);
    if (app.method === "secret") setAsking(scope);
    else connect.mutate({ scope, return_to: `/${appHash(app.id)}` });
  };
  const disabled = !app.configured || connect.isPending || blocked(app, preferred) !== null;
  return (
    <div className="relative flex shrink-0 flex-col items-end gap-2">
      {share ? (
        <button type="button" className="app-share cursor-pointer text-xs font-semibold text-accent disabled:cursor-default disabled:opacity-50" disabled={!app.configured || connect.isPending} onClick={() => start("team")}>
          + Share
        </button>
      ) : (
        <div className="flex">
          <button
            type="button"
            className={cx(button, "app-connect rounded-r-none")}
            disabled={disabled}
            title={app.configured ? (blocked(app, preferred) ?? undefined) : "An administrator has to finish setting this app up first."}
            onClick={() => start(preferred)}
          >
            {connect.isPending && !asking ? "Opening…" : hasAccounts ? "Connect New" : "Connect account"}
          </button>
          <button
            type="button"
            aria-label="Connect for"
            aria-haspopup="menu"
            aria-expanded={menu}
            className={cx(button, "app-connect-menu rounded-l-none border-l-0 px-2")}
            disabled={!app.configured || connect.isPending}
            onClick={() => setMenu(!menu)}
          >
            ▾
          </button>
        </div>
      )}
      {menu && (
        <ul role="menu" className="absolute top-full right-0 z-10 mt-1 w-72 rounded-xl border border-line bg-elevated p-1 shadow-lg">
          {SCOPES.filter(({ scope }) => app.scopes_allowed.includes(scope)).map(({ scope, name, line }) => {
            const reason = blocked(app, scope);
            return (
              <li key={scope} role="none">
                <button
                  type="button"
                  role="menuitem"
                  className="flex w-full cursor-pointer flex-col items-start rounded-lg px-3 py-2 text-left hover:bg-surface-hover disabled:cursor-default disabled:opacity-50"
                  disabled={reason !== null}
                  title={reason ?? undefined}
                  onClick={() => start(scope)}
                >
                  <span className="text-sm font-semibold">{name}</span>
                  <span className="text-xs text-muted">{reason ?? line}</span>
                </button>
              </li>
            );
          })}
        </ul>
      )}
      {asking && (
        <form
          className="app-secret-form flex w-72 flex-col gap-2 rounded-xl border border-line bg-surface p-3"
          onSubmit={(event) => {
            event.preventDefault();
            connect.mutate(
              { scope: asking, return_to: `/${appHash(app.id)}`, secret },
              { onSuccess: () => { setAsking(null); setSecret(""); } },
            );
          }}
        >
          <label className="flex flex-col gap-1 text-sm">
            <span className="font-semibold">{app.secret_label ?? "Secret"}</span>
            <input type="password" autoComplete="off" maxLength={512} required className={control} value={secret} onChange={(event) => setSecret(event.target.value)} />
          </label>
          {app.secret_help && <p className="text-xs text-muted">{app.secret_help}</p>}
          <div className="flex justify-end gap-2">
            <button type="button" className={button} onClick={() => setAsking(null)}>
              Cancel
            </button>
            <button type="submit" className={button} disabled={connect.isPending || secret.trim() === ""}>
              {connect.isPending ? "Checking…" : "Connect"}
            </button>
          </div>
        </form>
      )}
      {connect.isError && <p className="app-connect-error max-w-72 text-right text-xs text-danger">{connect.error.message}</p>}
    </div>
  );
}
