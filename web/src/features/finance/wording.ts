// The page's words for what the server decided. The server states the facts (`stage`, `kind`, the amounts); this only says them, and a value it does not know is shown as the server
// sent it, so a new stage is read and not hidden.
import type { BankCheckLine, OpenHold } from "@/shared/api";

export const STAGE: Record<OpenHold["stage"], { words: string; tone: "attention" | "waiting" | "ready" }> = {
  needs_call: { words: "Needs a call", tone: "attention" },
  vendor_denied: { words: "Vendor denied the change", tone: "attention" },
  call_does_not_count: { words: "The call does not count", tone: "attention" },
  ready_to_release: { words: "Ready for a second person", tone: "ready" },
  review: { words: "Likely duplicate: to review", tone: "waiting" },
};

/** What each kind of line is, and how serious: the first four are money that left in a way no approved run asked for. */
export const KIND: Record<BankCheckLine["kind"], { words: string; serious: boolean }> = {
  outside: { words: "Paid outside any run", serious: true },
  redirected: { words: "Paid to another account", serious: true },
  twice: { words: "Paid twice", serious: true },
  different: { words: "Paid a different amount", serious: true },
  unseen: { words: "Asked for, not seen at the bank", serious: false },
  unplaced: { words: "No bill it belongs to", serious: false },
  paid_twice: { words: "A bill paid twice", serious: true },
};

export const KINDS = Object.keys(KIND) as BankCheckLine["kind"][];

/** `1240.00` and `EUR`, as the server sent them: a string is never turned into a number here, so no digit is rounded. */
export const money = (amount: string, currency: string) => `${amount} ${currency}`;

export function age(days: number | null | undefined): string {
  if (days === null || days === undefined) return "age unknown";
  if (days === 0) return "today";
  return days === 1 ? "1 day" : `${days} days`;
}
