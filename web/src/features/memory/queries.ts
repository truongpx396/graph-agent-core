import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef } from "react";
import { useChat } from "@/features/chat";
import { useWorkspace } from "@/features/workspace";
import type { MemorySuggestion } from "@/shared/api";
import { answerSuggestion, listSuggestions, lookForSuggestions } from "./api";

/** How long the person has to be quiet after an answer before the conversation is read for facts: a question in the middle of a chat interrupts it. */
export const PAUSE_MS = 20_000;

/** One the person saved stays in view with its Forget, though the server lists only what is unanswered. */
export type Shown = MemorySuggestion & { saved?: boolean };
const NONE: Shown[] = [];

function useKey() {
  const threadId = useChat((state) => state.threadId);
  const tenant = useWorkspace((state) => state.tenant);
  const principal = useWorkspace((state) => state.principal);
  return { threadId, tenant, principal };
}
const keyOf = ({ threadId, tenant, principal }: ReturnType<typeof useKey>) => ["memory-suggestions", tenant, principal, threadId];

/** The facts suggested in the open conversation. Asks for more once the person has paused after a turn that ran on this page. */
export function useMemorySuggestions(on: boolean): Shown[] {
  const client = useQueryClient();
  const { threadId, tenant, principal } = useKey();
  // Only this person's own conversation (`access` is a teammate's), and only one the server knows of.
  const enabled = useChat((state) => state.access === null) && on;
  const busy = useChat((state) => state.turn !== null);
  const known = useChat((state) => state.historyThreadId !== null);
  const queryKey = keyOf({ threadId, tenant, principal });
  const { data } = useQuery({ queryKey, queryFn: async (): Promise<Shown[]> => (await listSuggestions(threadId)).suggestions, enabled: enabled && known, retry: false, staleTime: Infinity });
  const ran = useRef<string | null>(null);

  useEffect(() => {
    if (busy) ran.current = threadId;
    if (!enabled || busy || ran.current !== threadId) return undefined;
    const timer = setTimeout(() => {
      ran.current = null;
      const show = ({ suggestions }: { suggestions: MemorySuggestion[] }) =>
        client.setQueryData<Shown[]>(keyOf({ threadId, tenant, principal }), (before = []) => [...before.filter((item) => item.saved), ...suggestions]);
      // Extra to the conversation: one that could not be read has no suggestions, and the page says nothing about it.
      lookForSuggestions(threadId).then(show, () => {});
    }, PAUSE_MS);
    return () => clearTimeout(timer);
  }, [busy, enabled, threadId, tenant, principal, client]);
  return data ?? NONE;
}

export function useAnswer() {
  const client = useQueryClient();
  const key = useKey();
  return useMutation({
    mutationFn: ({ id, remember }: { id: string; remember: boolean }) => answerSuggestion(key.threadId, id, remember),
    onSuccess: (_, { id, remember }) =>
      client.setQueryData<Shown[]>(keyOf(key), (before = []) => before.flatMap((item) => (item.id !== id ? [item] : remember ? [{ ...item, saved: true }] : []))),
  });
}
