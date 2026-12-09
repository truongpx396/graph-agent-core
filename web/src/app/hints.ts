// A turn that started or ended in a conversation this person may read, heard from the server instead of found by asking (specs/035, RUNTIME_PATTERNS.md 168).
// The stream is a signal: each hint here only makes the page ask, as itself, the question it would have asked anyway on its poll, sooner.
import { type QueryClient, useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";
import { LIVE_KEY } from "@/features/chat";
import { SESSIONS_KEY } from "@/features/sessions";
import { useWorkspace } from "@/features/workspace";
import { type Hint, openHintStream } from "@/shared/api";
import { refreshAfterTurn } from "./refresh";

export function onHint(queryClient: QueryClient, hint: Hint): void {
  if (hint.kind === "started") {
    // The open conversation's turn is named by the server (`GET .../live`): ask now, and the store follows it. A conversation not open has no such query to refetch.
    void queryClient.invalidateQueries({ queryKey: [LIVE_KEY, hint.threadId] });
    // A run a pipeline started is a new conversation for the list.
    void queryClient.invalidateQueries({ queryKey: [SESSIONS_KEY] });
  } else {
    refreshAfterTurn(queryClient);
    // Hints may have been lost, so a turn may have started too.
    if (hint.kind === "resync") void queryClient.invalidateQueries({ queryKey: [LIVE_KEY] });
  }
}

/** One stream for the tab while signed in. Who the person is decides what they hear, and the server reads that once at connect, so a new identity is a new stream. */
export function useTurnHints(enabled: boolean): void {
  const queryClient = useQueryClient();
  const tenant = useWorkspace((state) => state.tenant);
  const principal = useWorkspace((state) => state.principal);
  useEffect(() => {
    if (!enabled) return undefined;
    return openHintStream((hint) => onHint(queryClient, hint));
    // `tenant` and `principal` are not read in the effect: a change of either is the reason to run it again.
    // oxlint-disable-next-line react/exhaustive-effect-dependencies
  }, [enabled, queryClient, tenant, principal]);
}
