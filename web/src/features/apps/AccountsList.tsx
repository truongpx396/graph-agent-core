import type { AppAccount, AppDetail } from "@/shared/api";
import { AccountRow } from "./AccountRow";
import { ConnectButton } from "./ConnectButton";
import type { Disconnected } from "./queries";

interface Props {
  title: string;
  app: AppDetail;
  accounts: AppAccount[];
  canChange: boolean;
  /** The team's group, for someone who may add to it: a "+ Share" beside the title. */
  share?: boolean;
  onDisconnected: (name: string, done: Disconnected) => void;
}

/** One group of accounts: the person's own, or the team's. */
export function AccountsList({ title, app, accounts, canChange, share = false, onDisconnected }: Props) {
  return (
    <div className="flex flex-col gap-1.5">
      <div className="flex items-start justify-between gap-2">
        <h4 className="text-xs font-semibold text-ink-2">{title}</h4>
        {share && <ConnectButton app={app} share />}
      </div>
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
