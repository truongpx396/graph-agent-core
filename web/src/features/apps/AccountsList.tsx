import type { AppAccount, AppDetail } from "@/shared/api";
import { AccountRow } from "./AccountRow";
import type { Disconnected } from "./queries";

interface Props {
  title: string;
  app: AppDetail;
  accounts: AppAccount[];
  canChange: boolean;
  onDisconnected: (name: string, done: Disconnected) => void;
}

/** One group of accounts: the person's own, or the team's. */
export function AccountsList({ title, app, accounts, canChange, onDisconnected }: Props) {
  return (
    <div className="flex flex-col gap-1.5">
      <h4 className="text-xs font-semibold text-ink-2">{title}</h4>
      {accounts.length === 0 ? (
        <p className="text-xs text-muted">None yet.</p>
      ) : (
        <ul className="flex flex-col gap-1.5">
          {accounts.map((account) => (
            <AccountRow key={account.id} app={app} account={account} canChange={canChange} onDisconnected={onDisconnected} />
          ))}
        </ul>
      )}
    </div>
  );
}
