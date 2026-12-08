// A turn this page did not start, shown as it happens (RUNTIME_PATTERNS.md 165): a system run's request id goes to the pipeline that started it, so the
// team saw nothing until it ended. The server names the turn running in the open conversation and the store follows it.
import { useQuery } from "@tanstack/react-query";
import { useEffect } from "react";
import { readLiveTurn } from "../api";
import { useChat } from "./store";

/** How often an open team conversation is asked whether a turn started in it. One of the person's own is asked once, when it is opened. */
export const LIVE_EVERY_MS = 5_000;

export function useLiveTurn(enabled: boolean): void {
  const threadId = useChat((state) => state.historyThreadId);
  // Paused counts as quiet: an approver may answer from another page or from Slack, and what runs then is the pause's outcome.
  const quiet = useChat((state) => state.turn === null || state.turn.phase === "paused");
  const team = useChat((state) => state.access !== null);
  const { data } = useQuery({
    queryKey: ["live", threadId],
    queryFn: () => readLiveTurn(threadId ?? ""),
    enabled: enabled && threadId !== null && quiet,
    refetchInterval: team ? LIVE_EVERY_MS : false,
    staleTime: 0,
    gcTime: 0,
  });
  useEffect(() => {
    if (data && threadId !== null) useChat.getState().watch(threadId, data.request_id);
  }, [data, threadId]);
}
