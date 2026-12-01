// A pause shown as a Paperclip confirmation card, and the reading of what a person did with it.
import type { Interaction } from "./paperclip.js";
import type { Pending } from "./runtime.js";

const PREFIX = "gac:v1:";
const DETAILS_LIMIT = 20_000;

export interface CardRef {
  approvalId: string;
  runId: string;
  user: string;
}

export interface Card {
  kind: "request_confirmation";
  idempotencyKey: string;
  sourceRunId: string;
  title: string;
  continuationPolicy: "wake_assignee";
  resolverPolicy: "human_only";
  addresseeUserId: string;
  payload: {
    version: 1;
    prompt: string;
    acceptLabel: string;
    rejectLabel: string;
    detailsMarkdown: string;
    supersedeOnUserComment: false;
  };
}

// The user comes last: it may hold a ":" and neither of the others does.
const KEY = /^gac:v1:(apr_[A-Za-z0-9]+):([A-Za-z0-9-]+):(.+)$/;

/** The card is one of this adapter's, made by this agent, for the person its key names. */
export function ourCard(row: Interaction, agentId: string): CardRef | null {
  if (row.kind !== "request_confirmation" || row.createdByAgentId !== agentId || row.createdByUserId) return null;
  const found = KEY.exec(row.idempotencyKey ?? "");
  if (!found) return null;
  const [, approvalId, runId, user] = found as unknown as [string, string, string, string];
  return user === row.addresseeUserId ? { approvalId, runId, user } : null;
}

/** What `user` themself decided on the card, or null. A decision an agent relayed, or one made by anyone else, is not theirs. */
export function decisionOf(row: Interaction, user: string): "approve" | "decline" | null {
  if (row.resolvedByAgentId || row.addresseeUserId !== user || row.resolvedByUserId !== user) return null;
  if (row.status === "accepted") return "approve";
  return row.status === "rejected" ? "decline" : null;
}

/** Characters that hide or reorder what a person reads are shown as their codes. */
const visible = (value: string): string =>
  value.replace(/[\u0000-\u0008\u000b-\u001f\u007f-\u009f\u200b-\u200f\u2028-\u202e\u2060-\u2069\ufeff]/g, (c) => `\\u${c.charCodeAt(0).toString(16).padStart(4, "0")}`);

const clip = (value: string, limit: number): string => (value.length <= limit ? value : `${value.slice(0, limit - 1)}…`).trim();

/** The same arguments read the same whatever order their keys arrive in. */
const stable = (value: unknown): string =>
  JSON.stringify(value, (_key, inner: unknown) =>
    inner && typeof inner === "object" && !Array.isArray(inner) ? Object.fromEntries(Object.entries(inner).sort(([a], [b]) => (a < b ? -1 : 1))) : inner,
  );

/** Inside a fence nothing is rendered: no link, no image, no markup the model wrote. */
function fenced(body: string): string {
  const longest = Math.max(2, ...(body.match(/`+/g) ?? []).map((run) => run.length));
  const fence = "`".repeat(longest + 1);
  return `${fence}text\n${body}\n${fence}`;
}

function details(pending: Pending): string {
  const field = (name: string, value: string | null | undefined): string => (value ? `\n   ${name}: ${visible(value).replace(/\n/g, "\n      ")}` : "");
  const actions = pending.items
    .map((item, index) => {
      const undo = item.reversible ? "can be undone" : "cannot be undone";
      return `${index + 1}. ${visible(item.title)} (${item.tier}, ${undo})${field("Effect", item.effect)}${field("Target", item.target)}${field("Visible to", item.visible_to)}`;
    })
    .join("\n\n");
  const calls = pending.toolCalls.map((call) => `${visible(call.name)} ${visible(stable(call.args))}`).join("\n");
  const whole = fenced(`${actions}\n\nArguments:\n${calls}`);
  if (whole.length <= DETAILS_LIMIT) return whole;
  const warning = "**Not everything is shown: it is too long for a card. Decline unless you know what it holds.**\n\n";
  let room = DETAILS_LIMIT - warning.length;
  let cut = `${actions}\n\nArguments (cut):\n${calls}`;
  while (fenced(cut).length > room) cut = cut.slice(0, Math.max(0, cut.length - (fenced(cut).length - room) - 1));
  return `${warning}${fenced(cut)}`;
}

export function buildCard(pending: Pending, ref: CardRef): Card {
  const titles = pending.items.map((item) => visible(item.title));
  const count = titles.length === 1 ? "one action" : `${titles.length} actions`;
  return {
    kind: "request_confirmation",
    idempotencyKey: `${PREFIX}${ref.approvalId}:${ref.runId}:${ref.user}`,
    sourceRunId: ref.runId,
    title: clip(titles.length === 1 ? `Approve: ${titles[0]}` : `Approve ${count}`, 240),
    continuationPolicy: "wake_assignee",
    resolverPolicy: "human_only",
    addresseeUserId: ref.user,
    payload: {
      version: 1,
      prompt: clip(`The agent wants to run ${count}: ${titles.join("; ")}. Approve?`, 1000),
      acceptLabel: "Approve",
      rejectLabel: "Decline",
      detailsMarkdown: details(pending),
      supersedeOnUserComment: false,
    },
  };
}

/** The card a person answered says what is waiting now. */
export function sameCard(row: Interaction, expected: Card): boolean {
  const shown = row.payload ?? {};
  const wanted = expected.payload;
  return (
    row.title === expected.title &&
    shown["prompt"] === wanted.prompt &&
    shown["detailsMarkdown"] === wanted.detailsMarkdown &&
    shown["acceptLabel"] === wanted.acceptLabel &&
    shown["rejectLabel"] === wanted.rejectLabel
  );
}
