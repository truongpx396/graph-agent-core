import { type FormEvent, useState } from "react";
import { button, control, cx, iconButton, navWords } from "@/shared/lib/classes";
import { Icon } from "@/shared/ui/icons";
import { lastOrganization } from "./pkce";
import { useAuth } from "./store";

/** Identity mode only: who is signed in (at the foot of the navigation), or where to sign in (above the page). It replaces the tenant and principal pickers. */
export function AuthBox() {
  const { who, note, signIn, signOut } = useAuth();
  const [organization, setOrganization] = useState(lastOrganization);
  const submit = (event: FormEvent) => {
    event.preventDefault();
    void signIn(organization);
  };
  return (
    <form id="authBox" className={cx("relative flex min-w-0 items-center gap-1.5", who && "px-2 py-1 phone:col-span-2")} onSubmit={submit}>
      {who ? (
        <>
          <span aria-hidden="true" title={`Signed in as ${who}`} className="flex size-6 shrink-0 items-center justify-center rounded-full bg-surface-hover text-xs font-semibold text-ink-2 uppercase desk:group-data-folded/nav:mx-auto">
            {who.charAt(0)}
          </span>
          <span id="authWho" title={who} className={cx(navWords, "text-sm font-semibold")}>
            {who}
          </span>
          <button type="button" id="authSignOut" className={cx(iconButton, "desk:group-data-folded/nav:hidden")} title="Sign out" aria-label="Sign out" onClick={signOut}>
            <Icon name="exit" label="" className="size-4" />
          </button>
        </>
      ) : (
        <>
          <input
            id="authOrg"
            className={cx(control, "w-28")}
            placeholder="organization"
            aria-label="Organization"
            autoComplete="organization"
            spellCheck={false}
            value={organization}
            onChange={(event) => setOrganization(event.target.value)}
          />
          <button type="submit" id="authSignIn" className={button}>
            Sign in
          </button>
        </>
      )}
      <output id="authNote" className="text-xs text-muted empty:hidden">
        {note ?? (who ? "" : "Sign in to chat.")}
      </output>
    </form>
  );
}
