import { useCallback, useEffect, useRef, useState } from "react";
import type { WaitingApproval } from "@/shared/api";

type Permission = NotificationPermission | "unsupported";

const current = (): Permission => (typeof Notification === "undefined" ? "unsupported" : Notification.permission);
const idOf = (waiting: WaitingApproval) => waiting.approval_id ?? waiting.thread_id;

/**
 * A browser notification for a NEW approval, and only while the tab is hidden: what is on screen needs none. What was already waiting when
 * the page first looked is not news.
 */
export function useNotifications(waiting: WaitingApproval[] | undefined) {
  const [permission, setPermission] = useState<Permission>(current);
  const seen = useRef<Set<string> | null>(null);
  useEffect(() => {
    if (!waiting) return;
    const known = seen.current;
    seen.current = new Set(waiting.map(idOf));
    if (!known || permission !== "granted" || !document.hidden) return;
    for (const approval of waiting.filter((item) => !known.has(idOf(item)))) {
      // The title only: an effect can quote what a message said.
      const shown = new Notification("Waiting for your approval", { body: approval.items?.[0]?.title ?? approval.session_title, tag: idOf(approval) });
      shown.addEventListener("click", () => window.focus());
    }
  }, [waiting, permission]);
  // Only ever from the person's own click: a page that asks on load is refused for good.
  const ask = useCallback(async () => setPermission(await Notification.requestPermission()), []);
  return { permission, ask };
}
