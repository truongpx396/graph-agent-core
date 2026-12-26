import type { AppAccount } from "@/shared/api";

const RELATIVE = new Intl.RelativeTimeFormat("en", { numeric: "auto" });
const STEPS: [Intl.RelativeTimeFormatUnit, number][] = [
  ["year", 365 * 86_400],
  ["month", 30 * 86_400],
  ["day", 86_400],
  ["hour", 3_600],
  ["minute", 60],
];

/** "2 days ago", "just now". */
export function ago(iso: string, now: number = Date.now()): string {
  const seconds = (new Date(iso).getTime() - now) / 1000;
  const step = STEPS.find(([, size]) => Math.abs(seconds) >= size);
  return step ? RELATIVE.format(Math.round(seconds / step[1]), step[0]) : "just now";
}

/** One group of accounts (the person's own, or the team's), read only: renaming, choosing and removing come with managing accounts. */
export function AccountsList({ title, accounts }: { title: string; accounts: AppAccount[] }) {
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
              {account.status === "needs_reconnect" && <span className="app-reconnect text-xs text-ink-2">Reconnect needed</span>}
              <span className="ml-auto text-xs text-muted" title={account.connected_at}>
                {account.last_used_at ? `Used ${ago(account.last_used_at)}` : `Connected ${ago(account.connected_at)}`}
              </span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
