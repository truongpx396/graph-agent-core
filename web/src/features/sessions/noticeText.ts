// How a team notice reads (specs/034, Part 8, docs/CHANNEL_PATTERNS.md 178). Its text is plain text a server wrote for Slack as much as for this page, so nothing is added to
// it there: this page picks out what it can recognise (what happened, which run, which ticket or reference) and shows the rest as written. A wording it does not know is shown
// whole, so a notice never disappears for being phrased otherwise.
const PLAYBOOK = "[a-z0-9][a-z0-9-]{1,63}";
const REF = "[A-Za-z0-9][A-Za-z0-9._-]{0,63}";

/** The three notices about a team run (`system_runs.announce_*`, `system_run_expiry`): each names the run as `playbook · reference`. */
export interface RunNotice {
  /** What happened, in a few words. */
  headline: string;
  domain: string;
  playbook: string;
  reference: string;
  /** What the notice says after it. `routine` when it only repeats what the page's own button does. */
  detail: string;
  routine: boolean;
}

export interface NoticePart {
  kind: "text" | "strong" | "code" | "muted";
  text: string;
}

export interface NoticeView {
  run: RunNotice | null;
  parts: NoticePart[];
  /** The reference of the mail it is about, when it names one: the key to the subject. */
  reference: string | null;
}

const RUN_NOTICES: { pattern: RegExp; make: (m: string[]) => RunNotice }[] = [
  {
    pattern: new RegExp(`^A team run is waiting for an approver in (\\S+): (${PLAYBOOK}) · (${REF})\\. ([\\s\\S]*)$`),
    make: ([, domain = "", playbook = "", reference = "", detail = ""]) => ({ headline: "Waiting for an approver", domain, playbook, reference, detail, routine: true }),
  },
  {
    pattern: new RegExp(`^A team run stopped before it finished in (\\S+): (${PLAYBOOK}) · (${REF}) \\(([^)]*)\\)\\. ([\\s\\S]*)$`),
    make: ([, domain = "", playbook = "", reference = "", why = "", detail = ""]) => ({ headline: `Stopped before it finished (${why})`, domain, playbook, reference, detail, routine: false }),
  },
  {
    pattern: new RegExp(`^A team run in (\\S+) was cancelled: nobody answered it in time \\((${PLAYBOOK}) · (${REF})\\)\\. ([\\s\\S]*)$`),
    make: ([, domain = "", playbook = "", reference = "", detail = ""]) => ({ headline: "Cancelled: nobody answered it in time", domain, playbook, reference, detail, routine: false }),
  },
];

// What is picked out of any other notice: "(ref id)" and "Ticket #89". The first is a reference to a mail a subject can be found for; both stand out from the sentence.
const INLINE = new RegExp(`\\(ref (${REF})\\)|\\b(?:Ticket|Incident) #\\d+`, "g");
// "Held back: ...", "Team mailbox: ...", "[ecorp] Ticket #89 escalated by lead (f5d13509): ...": the words before the first colon say what the notice is.
const LEAD = /^(\[[^\]\n]{1,40}\] )?([^:\n]{2,100}): /;

function inline(text: string, base: "text" | "strong", into: NoticePart[], seen: { reference: string | null }) {
  let from = 0;
  for (const found of text.matchAll(INLINE)) {
    const at = found.index ?? 0;
    if (at > from) into.push({ kind: base, text: text.slice(from, at) });
    if (found[1]) {
      into.push({ kind: base, text: "(ref " }, { kind: "code", text: found[1] }, { kind: base, text: ")" });
      seen.reference ??= found[1];
    } else {
      into.push({ kind: "strong", text: found[0] });
    }
    from = at + found[0].length;
  }
  if (from < text.length) into.push({ kind: base, text: text.slice(from) });
}

export function noticeView(text: string): NoticeView {
  for (const { pattern, make } of RUN_NOTICES) {
    const match = pattern.exec(text);
    if (match) {
      const run = make([...match]);
      return { run, parts: [], reference: run.reference };
    }
  }
  const parts: NoticePart[] = [];
  const seen: { reference: string | null } = { reference: null };
  const lead = LEAD.exec(text);
  let rest = text;
  if (lead) {
    if (lead[1]) parts.push({ kind: "muted", text: lead[1] });
    inline(lead[2] ?? "", "strong", parts, seen);
    parts.push({ kind: "text", text: ": " });
    rest = text.slice(lead[0].length);
  }
  inline(rest, "text", parts, seen);
  return { run: null, parts, reference: seen.reference };
}

/** The parts with a key each: where in the text the part starts, which no two share. */
export function keyed(parts: readonly NoticePart[]): { key: number; part: NoticePart }[] {
  let at = 0;
  return parts.map((part) => {
    const key = at;
    at += part.text.length;
    return { key, part };
  });
}
