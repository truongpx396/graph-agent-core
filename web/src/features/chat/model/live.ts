// A turn this page did not start, shown as it happens (RUNTIME_PATTERNS.md 165): a system run's request id goes to the pipeline that started it, so the
// team saw nothing until it ended. The server names the turn running in the open conversation and the store follows it.
import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef } from "react";
import { safetyPoll, useHintsUp } from "@/shared/api";
import { readLiveTurn } from "../api";
import { useChat } from "./store";

/** The query's key: a hint that a turn started refetches it at once (app/hints.ts). */
export const LIVE_KEY = "live";

/** How soon an open team conversation is asked again after a first answer that named no turn. One of the person's own is asked once, when it is opened. */
export const LIVE_EVERY_MS = 5_000;
/** The longest wait: what the page's other lists use (`APPROVALS_EVERY_MS`). A turn started in a conversation nobody is typing in is seen within this. */
export const LIVE_IDLE_MAX_MS = 60_000;

/** The wait after `misses` answers in a row that named no turn: 5, 10, 20, 40 s, then 60 s. A conversation where nothing starts was asked every 5 s for as
 * long as it was open: a request each time in the network log, through the front door, and in the API's access log, all of them answered "none". */
export const liveDelay = (misses: number): number => Math.min(LIVE_EVERY_MS * 2 ** Math.max(misses - 1, 0), LIVE_IDLE_MAX_MS);

export function useLiveTurn(enabled: boolean): void {
  const threadId = useChat((state) => state.historyThreadId);
  // Paused counts as quiet: an approver may answer from another page or from Slack, and what runs then is the pause's outcome.
  const quiet = useChat((state) => state.turn === null || state.turn.phase === "paused");
  const team = useChat((state) => state.access !== null);
  // While the server's hint stream is up it says when a turn starts, and this is only the net for a hint that was lost (specs/035).
  const hinted = useHintsUp();
  const misses = useRef(0);
  // Back to the short wait when something may have changed: another conversation, a turn of this page's own that just ended, or the person coming back to the tab.
  useEffect(() => {
    if (threadId !== null && quiet) misses.current = 0;
  }, [threadId, quiet]);
  useEffect(() => {
    const back = () => {
      if (!document.hidden) misses.current = 0;
    };
    document.addEventListener("visibilitychange", back);
    return () => document.removeEventListener("visibilitychange", back);
  }, []);
  const { data } = useQuery({
    queryKey: [LIVE_KEY, threadId],
    queryFn: async () => {
      const live = await readLiveTurn(threadId ?? "");
      misses.current = live ? 0 : misses.current + 1;
      return live;
    },
    enabled: enabled && threadId !== null && quiet,
    refetchInterval: team ? () => safetyPoll(liveDelay(misses.current), hinted) : false,
    staleTime: 0,
    gcTime: 0,
  });
  useEffect(() => {
    if (data && threadId !== null) useChat.getState().watch(threadId, data.request_id);
  }, [data, threadId]);
}
