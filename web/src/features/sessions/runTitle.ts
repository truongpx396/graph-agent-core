// How a system run is named in the lists (specs/034, Part 8, docs/CHANNEL_PATTERNS.md 178). The server builds its title as `playbook · reference` (`title_for`), where the
// reference is an id the pipeline chose; the subject of the mail it is about comes beside it (`mail_subject`) for a person who may work the team's mail.
import type { SessionSummary } from "@/shared/api";

/** A thread id only the system-run route derives (`THREAD_PREFIX`): a person's own chat is titled by what they typed and is never read as `playbook · reference`. */
export const isSystemRun = (threadId: string) => threadId.startsWith("sysrun:");

/** `playbook · reference`, split. A title in any other shape is shown whole. */
export function titleParts(title: string): { name: string; reference: string | null } {
  const at = title.indexOf(" · ");
  return at === -1 ? { name: title, reference: null } : { name: title.slice(0, at), reference: title.slice(at + 3) };
}

/** A playbook's name as words ("mail-incident-report" is "Incident report"): the name on disk is for who writes them, and stays in the tooltip. */
export function playbookWords(name: string): string {
  const words = name.replace(/^mail-/, "").replaceAll("-", " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

/** Each system run's reference with the subject its mail has, from the conversation list: the join a notice (which names a run by its reference) needs. */
export function subjectsByReference(sessions: readonly SessionSummary[]): ReadonlyMap<string, string> {
  const found = new Map<string, string>();
  for (const session of sessions) {
    const reference = session.system_run ? titleParts(session.title).reference : null;
    if (reference && session.mail_subject) found.set(reference, session.mail_subject);
  }
  return found;
}
