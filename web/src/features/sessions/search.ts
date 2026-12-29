import type { SessionSummary } from "@/shared/api";

/** Without case and accents, so "Hop dong" finds "Hợp đồng". "đ" is a letter of its own, not a "d" with a mark, and is told apart by hand. */
const fold = (text: string) => text.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase().replaceAll("đ", "d");

/** Whether a conversation is what was searched for: every word is in its title, or in the subject of the mail a run is about. */
export function matches(session: Pick<SessionSummary, "title" | "mail_subject">, query: string): boolean {
  const text = fold(`${session.title} ${session.mail_subject ?? ""}`);
  return fold(query).split(/\s+/).every((word) => text.includes(word));
}
