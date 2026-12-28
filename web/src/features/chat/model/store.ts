// The live conversation: what has been said since it was opened, and the one turn that may be in flight. Replayed history is server
// state and stays with TanStack Query (features/sessions).
import { create } from "zustand";
import { ApiError, type ChatEvent, type PendingApproval, readEventStream, type ToolCall } from "@/shared/api";
import { randomId } from "@/shared/lib/id";
import { cancelTurn, compactThread, readPendingApproval, rereadTurn, resumeTurn, startTurn } from "../api";
import { type AssistantEntry, assistantEntry, type Entry, pausedTrail } from "./entry";
import { noticeFor } from "./notice";
import { applyEvent, interrupted, promote } from "./reducer";
import { follow } from "./stream";

export interface Attachment {
  /** What is sent: a URL or a data URI. */
  uri: string;
  /** What is shown: a data URI can be megabytes. */
  label: string;
}

/** Typed in place of a message: summarize the conversation's earlier turns now. */
export const COMPACT_COMMAND = "/compact";

export interface Turn {
  id: string;
  entryId: string;
  /** `paused` waits for a person at an approval: nothing is in flight, and they may leave and come back. */
  phase: "streaming" | "paused";
  /** When the current stretch of work began, for the time a finished turn reports. */
  since: number;
  abort: AbortController;
  /** A decision sent and not yet seen to take effect: until the graph goes on, nothing may say it did. */
  unconfirmed: { declined: string[] } | null;
}

/** What the person may do in a conversation that another person of the team started (specs/031). Null is their own: everything. The server decides; this only words the page. */
export interface Access {
  canSend: boolean;
  canApprove: boolean;
}

interface ChatState {
  threadId: string;
  /** Set when the open conversation is the team's and not the person's own. */
  access: Access | null;
  /** Set when this conversation was opened from the list, so its history is read. */
  historyThreadId: string | null;
  entries: Entry[];
  turn: Turn | null;
  /** The turn's stream dropped and is being read again. */
  reconnecting: boolean;
  /** The person asked for their messages to run autonomously. Off on load and in every other conversation: never saved (constitution). */
  autonomous: boolean;
  setAutonomous: (autonomous: boolean) => void;
  /** `/compact` sent as text, with nothing attached, is `compact` and not a message. */
  send: (text: string, attachment?: Attachment | null) => Promise<void>;
  compact: () => Promise<void>;
  decide: (approved: boolean) => Promise<void>;
  stop: () => Promise<void>;
  note: (text: string) => void;
  startFresh: () => void;
  open: (threadId: string, access?: Access | null) => void;
  restorePendingApproval: (threadId: string, pending: PendingApproval) => void;
  /** Follows a turn this page did not start in the open conversation (a system run, a teammate, an answer given from Slack), from its first event. */
  watch: (threadId: string, requestId: string) => void;
}

/** Errors after which the server may hold a pause this page is not showing: read what is waiting now. */
const READ_THE_PAUSE_AGAIN = new Set(["approval_superseded", "pending_approval"]);

const failureOf = (error: unknown) =>
  error instanceof ApiError
    ? { message: error.message, code: error.code, kind: error.kind, status: error.status }
    : { message: error instanceof Error ? error.message : String(error) };

/** Adds the stretch of work that just ended: a wait for the person is not work. */
const worked = (turn: Turn) => (entry: AssistantEntry) => ({ ...entry, workedMs: entry.workedMs + (Date.now() - turn.since) });

const begin = (entryId: string, phase: Turn["phase"] = "streaming"): Turn => ({
  id: randomId(),
  entryId,
  phase,
  since: Date.now(),
  abort: new AbortController(),
  unconfirmed: null,
});

export const useChat = create<ChatState>((set, get) => {
  /** False once the person has left that conversation or its turn has ended: whatever still arrives for it is dropped. */
  const isCurrent = (turnId: string) => get().turn?.id === turnId;

  function update(entryId: string, change: (entry: AssistantEntry) => AssistantEntry): void {
    set((state) => ({
      entries: state.entries.map((entry) => (entry.id === entryId && entry.kind === "assistant" ? change(entry) : entry)),
    }));
  }

  /** A pause the server holds and this page no longer shows, or shows an older one of. */
  async function readPause(threadId: string): Promise<void> {
    const pending = await readPendingApproval(threadId).catch(() => null);
    if (pending) get().restorePendingApproval(threadId, pending);
  }

  function dispatch(received: Turn, event: ChatEvent): void {
    if (event.type === "system_note") {
      get().note(event.content);
      return;
    }
    let turn = received;
    if (turn.unconfirmed && event.type !== "status" && event.type !== "error") {
      const { declined } = turn.unconfirmed;
      update(turn.entryId, (entry) => ({ ...entry, declined: [...entry.declined, ...declined] }));
      turn = { ...turn, unconfirmed: null };
      set({ turn });
    }
    update(turn.entryId, (entry) => applyEvent(entry, event));
    if (event.type === "approval_required") {
      update(turn.entryId, worked(turn));
      set({ turn: { ...turn, phase: "paused" } });
    }
    if (event.type === "done" || event.type === "error") {
      if (turn.phase === "streaming") update(turn.entryId, worked(turn));
      set({ turn: null, reconnecting: false });
    }
    // An answer that ended in an error before the graph went on may still be waiting for one.
    if (event.type === "error" && (turn.unconfirmed || READ_THE_PAUSE_AGAIN.has(event.code ?? ""))) void readPause(get().threadId);
  }

  /** Feeds one request's stream into the turn. A stream that just ends, without a pause or a terminal event, still releases the page. */
  async function consume(turn: Turn, request: Promise<Response>): Promise<void> {
    try {
      await follow(request, {
        signal: turn.abort.signal,
        wanted: () => isCurrent(turn.id) && get().turn?.phase === "streaming",
        onEvent: (event) => {
          const current = get().turn;
          if (current) dispatch(current, event);
        },
        onReconnecting: (reconnecting) => set({ reconnecting }),
      });
      const current = get().turn;
      if (current?.id !== turn.id || current.phase === "paused") return;
      update(turn.entryId, (entry) => ({ ...promote(entry), status: null, done: true }));
      update(turn.entryId, worked(current));
      set({ turn: null, reconnecting: false });
      if (current.unconfirmed) await readPause(get().threadId);
    } catch (error) {
      if (!isCurrent(turn.id)) return;
      const unanswered = get().turn?.unconfirmed;
      const failure = failureOf(error);
      update(turn.entryId, (entry) => interrupted(entry, noticeFor(failure, Boolean(entry.answer || entry.draft))));
      set({ turn: null, reconnecting: false });
      if (unanswered || READ_THE_PAUSE_AGAIN.has(failure.code ?? "")) await readPause(get().threadId);
    }
  }

  function leave(next: { threadId: string; historyThreadId: string | null; access?: Access | null }): void {
    // Stops reading, not the turn: the worker finishes it and it appears in the history.
    get().turn?.abort.abort();
    set({ ...next, access: next.access ?? null, entries: [], turn: null, reconnecting: false, autonomous: false });
  }

  return {
    threadId: randomId(),
    access: null,
    historyThreadId: null,
    entries: [],
    turn: null,
    reconnecting: false,
    autonomous: false,
    setAutonomous: (autonomous) => set({ autonomous }),
    async send(text, attachment) {
      if (get().turn) return; // one turn at a time
      if (!attachment && text.toLowerCase() === COMPACT_COMMAND) return get().compact();
      const entryId = randomId();
      const turn = begin(entryId);
      const shown = attachment ? `${text}\n[attached image: ${attachment.label}]` : text;
      set((state) => ({
        turn,
        entries: [
          ...state.entries,
          { kind: "user", id: randomId(), text: shown, ...(state.autonomous && { autonomous: true }) },
          assistantEntry(entryId, { since: turn.since }),
        ],
      }));
      const body = { message: text, thread_id: get().threadId, images: attachment ? [attachment.uri] : [], ...(get().autonomous && { autonomous: true }) };
      await consume(turn, startTurn(body, turn.abort.signal));
    },

    async compact() {
      if (get().turn) return;
      // Nothing was said here and nothing was opened: the server has no such conversation to compact.
      if (get().historyThreadId === null && !get().entries.some((entry) => entry.kind === "assistant")) {
        get().note("There is nothing to compact yet.");
        return;
      }
      const entryId = randomId();
      const turn = begin(entryId);
      set((state) => ({
        turn,
        entries: [
          ...state.entries,
          { kind: "user", id: randomId(), text: COMPACT_COMMAND },
          assistantEntry(entryId, { since: turn.since, status: "Summarizing earlier messages" }),
        ],
      }));
      await consume(turn, compactThread({ thread_id: get().threadId }, turn.abort.signal));
      // A command has no answer of its own: the server says what it did in a system line, so only a reply carrying a notice stays.
      set((state) => ({ entries: state.entries.filter((entry) => entry.id !== entryId || (entry.kind === "assistant" && entry.notice !== null)) }));
    },

    async decide(approved) {
      const paused = get().turn;
      if (paused?.phase !== "paused") return;
      const entry = get().entries.find((item) => item.id === paused.entryId);
      const approval = entry?.kind === "assistant" ? entry.approval : null;
      const titles = approval?.items.map((item) => item.title) ?? [];
      const declined = approved ? [] : titles.length > 0 ? titles : ["the request"];
      const turn: Turn = { ...paused, phase: "streaming", since: Date.now(), unconfirmed: { declined } };
      // Both changes happen before any await, so a double click cannot send two decisions for one pause.
      set({ turn });
      update(turn.entryId, (current) => ({ ...current, approval: null, status: approved ? "Working" : "Declining", started: false, since: turn.since }));
      // The id of the pause the person was shown: if another is waiting by now, nothing runs.
      const body = { thread_id: get().threadId, approved, ...(approval?.id ? { approval_id: approval.id } : {}) };
      await consume(turn, resumeTurn(body, turn.abort.signal));
    },

    async stop() {
      const turn = get().turn;
      if (!turn) return;
      try {
        const response = await cancelTurn({ thread_id: get().threadId });
        if (turn.phase === "paused") {
          // Nothing is in flight, so this response is the outcome. A refused cancel leaves the approval as it was.
          for await (const event of readEventStream<ChatEvent>(response)) {
            const current = get().turn;
            if (current?.id !== turn.id) return;
            dispatch(current, event);
          }
        } else {
          // The stream already being read reports the cancellation; this one only confirms it.
          await response.body?.cancel();
        }
      } catch {
        // Best effort: whether the stop took effect is what the turn's own stream says.
      }
    },

    note(text) {
      set((state) => ({ entries: [...state.entries, { kind: "system", id: randomId(), text }] }));
    },

    startFresh: () => leave({ threadId: randomId(), historyThreadId: null }),
    open: (threadId, access) => leave({ threadId, historyThreadId: threadId, access }),

    watch(threadId, requestId) {
      const current = get().turn;
      if (get().threadId !== threadId || current?.phase === "streaming") return;
      // A pause shown here that someone answered elsewhere: it is over, and what runs now is its outcome.
      if (current) update(current.entryId, (entry) => ({ ...entry, approval: null, status: null, done: true }));
      const entryId = randomId();
      const turn = begin(entryId);
      set((state) => ({ turn, entries: [...state.entries, assistantEntry(entryId, { since: turn.since })] }));
      void consume(turn, rereadTurn(requestId, null, turn.abort.signal));
    },

    restorePendingApproval(threadId, pending) {
      if (get().threadId !== threadId || get().turn) return;
      const entryId = randomId();
      const shown = { status: null, started: true } as const;
      if (!pending.resumable) {
        // The checkpoint's schema no longer matches this build: approve and decline would both be refused. The next message clears it.
        const notice = { tone: "lost", text: "A request in this conversation can't be answered after an app update." } as const;
        set((state) => ({ entries: [...state.entries, assistantEntry(entryId, { ...shown, done: true, notice })] }));
        return;
      }
      const approval = {
        id: pending.approval_id ?? null,
        calls: pending.tool_calls as unknown as ToolCall[],
        items: pending.items ?? [],
        approvableBy: pending.approvable_by ?? null,
      };
      set((state) => ({
        entries: [...state.entries, assistantEntry(entryId, { ...shown, ...pausedTrail(pending), approval })],
        turn: begin(entryId, "paused"),
      }));
    },
  };
});

/** Whose answer a pause needs when it is not this person's: the owner of the account it would act through. Null when they may answer it as any other. */
export const someoneElses = (approval: AssistantEntry["approval"]): string | null =>
  approval?.approvableBy && !approval.approvableBy.you ? approval.approvableBy.accounts.join(", ") : null;

/** The pause waiting for the person, if any. */
export function pendingApproval(state: ChatState): AssistantEntry["approval"] {
  if (state.turn?.phase !== "paused") return null;
  const entry = state.entries.find((item) => item.id === state.turn?.entryId);
  return entry?.kind === "assistant" ? entry.approval : null;
}
