import type { ApprovableBy, ApprovalItem, Citation, ConnectPrompt, PendingApproval, RunStartView, SessionMessage, Tier, ToolCall, TrailStep } from "@/shared/api";
import { usageFrom } from "./usage";

/** One tool call of a turn, in the server's words. */
export interface Step {
  /** Pairs its end with its start, also between parallel calls of one tool. */
  callId: string;
  /** Never shown: the person reads `label`. */
  tool: string;
  label: string;
  /** What this call is about, in the server's words: a search, a name, a filter. Null when there is nothing to add. */
  subject: string | null;
  tier: Tier | null;
  /** The specialist that made the call, when one did. */
  subagent: string | null;
  /** The `callId` of the call that handed the specialist this work. Null for the agent's own calls, and from an older server. */
  parentCallId: string | null;
  /** A write that ran with nobody asked (autonomous mode). The row says so. */
  autoApproved: boolean;
  outcome: "running" | "ok" | "error" | "refused";
  durationMs: number | null;
  summary: string | null;
  /** A connected-app call whose app must be connected first: shown as a connect card. Only while the turn is live; a kept step has none. */
  connect: ConnectPrompt | null;
}

/** A pause: what it asks about, and the id an answer to it names. */
export interface Approval {
  id: string | null;
  calls: ToolCall[];
  /** One per call, in order. Empty for a pause an older server recorded. */
  items: ApprovalItem[];
  /** Set when a call would act through somebody's personal account: only that person may answer, and the server says whether it is `you`. */
  approvableBy: ApprovableBy | null;
}

export interface Usage {
  model: string | null;
  route: string | null;
  /** Null when unknown, never zero. */
  tokens: number | null;
  /** Of the input, what the provider served from its prompt cache. Null when unknown. */
  cachedTokens: number | null;
  costUsd: number | null;
  calls: number;
}

/** A line from this app about the turn. `blocked`: a rule said no. `failed`: something broke. `lost`: what was waited for is gone. */
export interface Notice {
  tone: "plain" | "blocked" | "failed" | "lost";
  text: string;
  /** Who or what can change it. */
  hint?: string;
}

export interface AssistantEntry {
  kind: "assistant";
  id: string;
  /** What is happening now, or null once there is nothing to wait for. */
  status: string | null;
  /** A worker has the job. Until then the turn may be waiting for one. */
  started: boolean;
  /** When the wait for a worker began (epoch ms), for "Waiting to start". */
  since: number | null;
  steps: Step[];
  /** The turn is over: the steps fold away. */
  done: boolean;
  /** Time spent working, not counting a wait for the person. */
  workedMs: number;
  /** Streamed and not yet confirmed: a `retry` throws away this and nothing else. */
  draft: string;
  /** The committed answer, markdown. */
  answer: string;
  notice: Notice | null;
  clarification: { question: string; options: string[] } | null;
  /** The server's id for the answer, once it is one: what a rating names. */
  messageId: string | null;
  /** This person's rating, as the server last gave it. */
  rating: "up" | "down" | null;
  /** The answer restates a clarification already shown as buttons, so it is set back. */
  muted: boolean;
  approval: Approval | null;
  /** Titles of the calls the person declined. */
  declined: string[];
  usage: Usage | null;
  citations: Citation[];
  followups: string[];
}

/** `autonomous`: the person sent this message in autonomous mode, and it says so. `author`: who wrote it, in a conversation the team shares (specs/031).
 * `origin`: a system line that is a system run's opening, shown as who started the conversation and for what (specs/034, Part 5); `start` is that opening in parts. */
export type Entry =
  | AssistantEntry
  | { kind: "user" | "system"; id: string; text: string; autonomous?: boolean; author?: string; origin?: "system_run"; start?: RunStartView };

export function assistantEntry(id: string, over: Partial<AssistantEntry> = {}): AssistantEntry {
  return {
    kind: "assistant",
    id,
    status: "Working",
    started: false,
    since: null,
    steps: [],
    done: false,
    workedMs: 0,
    draft: "",
    answer: "",
    notice: null,
    messageId: null,
    rating: null,
    clarification: null,
    muted: false,
    approval: null,
    declined: [],
    usage: null,
    citations: [],
    followups: [],
    ...over,
  };
}

function keptStep(step: TrailStep): Step {
  return {
    callId: step.call_id,
    tool: step.tool,
    label: step.label,
    subject: step.subject ?? null,
    tier: step.tier ?? null,
    subagent: step.subagent ?? null,
    parentCallId: step.parent_call_id ?? null,
    autoApproved: step.auto_approved,
    // A kept step finished: one the server could not say more about is shown as having failed, never as running.
    outcome: step.outcome === "ok" || step.outcome === "refused" ? step.outcome : "error",
    durationMs: step.duration_ms ?? null,
    summary: step.summary ?? null,
    // Not kept: by the time a conversation is reopened the app may long be connected, and an old card would ask again.
    connect: null,
  };
}

/** What a turn that paused for an approval did before it paused (`PendingApproval.trail`), shown as it was while it ran: the steps and the time. Nothing when the server kept none. */
export function pausedTrail(pending: PendingApproval): Pick<AssistantEntry, "steps" | "workedMs"> | Record<string, never> {
  const { trail } = pending;
  return trail ? { steps: trail.steps.map(keptStep), workedMs: trail.worked_ms } : {};
}

/** A message replayed from `GET /chat/sessions/{id}/messages`. An answer brings back what it showed while it ran (its `trail`) when the server kept one: its
 * steps folded under "Worked for", and its usage line (CHANNEL_PATTERNS.md 167). */
export function replayedEntry(message: SessionMessage): Entry {
  const id = `history-${message.index}`;
  if (message.role === "user" || message.role === "system") {
    return { kind: message.role, id, text: message.text, ...(message.author ? { author: message.author } : {}), ...(message.origin ? { origin: message.origin } : {}), ...(message.start ? { start: message.start } : {}) };
  }
  const answer = { answer: message.text, messageId: message.message_id ?? null, rating: message.rating ?? null };
  const { trail } = message;
  const kept = trail ? { steps: trail.steps.map(keptStep), workedMs: trail.worked_ms, usage: trail.usage ? usageFrom(trail.usage) : null } : {};
  return assistantEntry(id, { status: null, started: true, done: true, ...answer, ...kept });
}
