import type { SessionSummary } from "@/shared/api";
import { hasWords } from "@/shared/lib/hasWords";

/** Whether a conversation is what was searched for: every word is in its title, or in the subject of the mail a run is about. */
export function matches(session: Pick<SessionSummary, "title" | "mail_subject">, query: string): boolean {
  return hasWords(`${session.title} ${session.mail_subject ?? ""}`, query);
}
