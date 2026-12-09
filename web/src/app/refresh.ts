// What a turn that ended or paused has just changed, wherever it ran: this page's own (app/wiring.ts) or another's (app/hints.ts).
import type { QueryClient } from "@tanstack/react-query";
import { CONTEXT_KEY, STEPS_KEY } from "@/features/chat";
import { APPROVALS_KEY, NOTICES_KEY, SESSIONS_KEY } from "@/features/sessions";

export function refreshAfterTurn(queryClient: QueryClient): void {
  // The conversation's row was just written, so the list is stale.
  void queryClient.invalidateQueries({ queryKey: [SESSIONS_KEY] });
  // A pause that just began, or was just answered, changes what needs the person.
  void queryClient.invalidateQueries({ queryKey: [APPROVALS_KEY] });
  // A turn can post to the team channel (an escalation, a handoff, an incident), and the post is a notice.
  void queryClient.invalidateQueries({ queryKey: [NOTICES_KEY] });
  // And the conversation now takes more of the context window, or after a summary less.
  void queryClient.invalidateQueries({ queryKey: [CONTEXT_KEY] });
  // And the playbook's steps: a pause or an answer settles where each one stands.
  void queryClient.invalidateQueries({ queryKey: [STEPS_KEY] });
}
