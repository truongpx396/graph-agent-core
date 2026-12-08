// What asks for the person, read once for the whole page (specs/034, Part 5): the pauses they may answer and what the team channel told the tenant. The header's
// counts and the two pages read the same result, and the browser notification for a new pause keeps working whichever page is showing, because the app holds
// this hook and not the page that lists them.
import { useState } from "react";
import { useWorkspace } from "@/features/workspace";
import type { Notice, WaitingApproval } from "@/shared/api";
import { useNotifications } from "./notify";
import { useApprovals, useNotices } from "./queries";
import { lastSeen, markSeen } from "./seen";

export type Inbox = {
  waiting: WaitingApproval[];
  waitingFailed: boolean;
  retry: () => void;
  permission: NotificationPermission | "unsupported";
  ask: () => Promise<void>;
  notices: Notice[];
  /** The highest notice id this person has caught up to, in this browser. */
  seen: number;
  fresh: number;
  freshCritical: boolean;
  catchUp: () => void;
};

export function useInbox(enabled: boolean): Inbox {
  const tenant = useWorkspace((state) => state.tenant);
  const principal = useWorkspace((state) => state.principal);
  const [background, setBackground] = useState(false);
  const approvals = useApprovals(enabled, background);
  const { permission, ask } = useNotifications(enabled ? approvals.data : undefined);
  if (background !== (permission === "granted")) setBackground(permission === "granted");
  const { data: notices = [] } = useNotices(enabled);
  // "Seen" is per tenant and person: switching either reads theirs.
  const who = `${tenant}\n${principal}`;
  const [seen, setSeen] = useState(() => ({ who, id: lastSeen(tenant, principal) }));
  if (seen.who !== who) setSeen({ who, id: lastSeen(tenant, principal) });
  const fresh = notices.filter((notice) => notice.id > seen.id);
  return {
    waiting: approvals.data ?? [],
    waitingFailed: approvals.isError,
    retry: () => void approvals.refetch(),
    permission,
    ask,
    notices,
    seen: seen.id,
    fresh: fresh.length,
    freshCritical: fresh.some((notice) => notice.severity === "critical"),
    catchUp: () => {
      if (notices.length === 0) return;
      const newest = Math.max(...notices.map((notice) => notice.id));
      markSeen(tenant, principal, newest);
      setSeen({ who, id: newest });
    },
  };
}
