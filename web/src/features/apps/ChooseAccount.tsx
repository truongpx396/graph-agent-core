import { ApiError } from "@/shared/api";
import { button, retryLine } from "@/shared/lib/classes";
import { useChoices } from "./queries";

/** One sign-in gave several accounts (the Facebook Pages a person manages): which one is this connection for? Nothing is connected until one is picked. */
export function ChooseAccount({ appId, choice, enabled, onDone }: { appId: string; choice: string; enabled: boolean; onDone: () => void }) {
  const { list, pick } = useChoices(appId, choice, enabled);
  const failed = pick.error ?? list.error;
  if (failed) {
    const gone = failed instanceof ApiError && failed.status < 500;
    return <p className={retryLine}>{gone ? failed.message : "Couldn't reach the server. Reload the page to try again."}</p>;
  }
  return (
    <section aria-labelledby="chooseTitle" className="app-choose flex w-full max-w-xl flex-col gap-3 rounded-lg bg-surface p-3">
      <h3 id="chooseTitle" className="text-sm font-semibold">
        Which one should the agent use?
      </h3>
      <p className="text-xs text-muted">Only the one you pick is connected. To add another, connect again.</p>
      <ul className="flex flex-col gap-2">
        {list.data?.accounts.map((account) => (
          <li key={account.id}>
            <button type="button" className={`${button} w-full justify-start text-left`} disabled={pick.isPending} onClick={() => pick.mutate(account.id, { onSuccess: onDone })}>
              {account.name}
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}
