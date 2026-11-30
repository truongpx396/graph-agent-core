// The runtime's HTTP API, as docs/INTEGRATION.md describes it.
import { setTimeout as sleep } from "node:timers/promises";

export interface ApprovalItem {
  call_id: string;
  tier: string;
  title: string;
  effect: string;
  target?: string | null;
  visible_to?: string | null;
  reversible: boolean;
}

export interface ToolCall {
  name: string;
  args: unknown;
}

export interface Pending {
  approvalId: string;
  items: ApprovalItem[];
  toolCalls: ToolCall[];
  resumable: boolean;
}

export interface Usage {
  model: string | null;
  inputTokens: number | null;
  outputTokens: number | null;
  costUsd: number | null;
}

export interface Citation {
  marker: string;
  title: string;
  source_url?: string | null;
}

interface Collected {
  text: string;
  usage: Usage | null;
  citations: Citation[];
  notes: string[];
}

/** How one stream ended. */
export type Outcome = Collected & ({ kind: "done" } | { kind: "waiting"; pending: Pending } | { kind: "error"; code: string; message: string });

/** An HTTP refusal before any stream: the front door's or the API's. */
export class RuntimeRefused extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    readonly retryAfterSec: number | null,
  ) {
    super(message);
  }
}

export class RuntimeUnreachable extends Error {}

export interface RuntimeOptions {
  apiUrl: string;
  domain: string;
  /** A new token for each request. */
  token: () => string;
  retryDelayMs?: number;
  /** Silence after which a stream is read again. The runtime sends a keepalive every 15 seconds. */
  idleMs?: number;
  /** How long a stopped turn may take to say so. */
  cancelGraceMs?: number;
}

export interface StreamOptions {
  /** Aborting asks the runtime to stop the turn; its own stream then says how it ended. */
  signal?: AbortSignal;
  /** The request may be sent again if nothing came back: only a turn with a `replay_key`. */
  resend: boolean;
  onTool?: (line: string) => void;
}

type Event = Record<string, unknown> & { type?: string };

async function refusal(response: Response): Promise<RuntimeRefused> {
  const body = (await response.json().catch(() => ({}))) as Record<string, unknown>;
  const code = typeof body["code"] === "string" ? body["code"] : `http_${response.status}`;
  const message = typeof body["message"] === "string" ? body["message"] : response.statusText || "refused";
  const after = Number(response.headers.get("retry-after"));
  return new RuntimeRefused(response.status, code, message, after > 0 ? after : null);
}

/** The frames of a server-sent event stream. `onBytes` hears every chunk, a keepalive included. */
async function* frames(body: AsyncIterable<Uint8Array>, onBytes: () => void): AsyncGenerator<{ id: string | null; data: string }> {
  const decoder = new TextDecoder();
  let buffer = "";
  let id: string | null = null;
  for await (const chunk of body) {
    onBytes();
    buffer += decoder.decode(chunk, { stream: true });
    for (let end = buffer.indexOf("\n"); end >= 0; end = buffer.indexOf("\n")) {
      const line = buffer.slice(0, end).replace(/\r$/, "");
      buffer = buffer.slice(end + 1);
      if (line.startsWith("id: ")) id = line.slice(4);
      else if (line.startsWith("data: ")) yield { id, data: line.slice(6) };
    }
  }
}

const textOr = (value: unknown, fallback: string): string => (typeof value === "string" && value !== "" ? value : fallback);
const numberOrNull = (value: unknown): number | null => (typeof value === "number" ? value : null);

function toPending(raw: Record<string, unknown>): Pending {
  return {
    approvalId: textOr(raw["approval_id"], ""),
    items: (raw["items"] ?? []) as ApprovalItem[],
    toolCalls: (raw["tool_calls"] ?? []) as ToolCall[],
    resumable: raw["resumable"] !== false,
  };
}

/** Folds one event into the stream's state, as docs/INTEGRATION.md "Events" says; returns the outcome on a terminal one. */
function apply(turn: Collected & { draft: string }, event: Event, onTool?: (line: string) => void): Outcome | null {
  const settled = (): Collected => ({ text: turn.text + turn.draft, usage: turn.usage, citations: turn.citations, notes: turn.notes });
  switch (event.type) {
    case "token":
      turn.draft += String(event["content"] ?? "");
      return null;
    case "retry":
      turn.draft = "";
      return null;
    case "tool_start":
      onTool?.([event["label"], event["subject"]].filter(Boolean).join(" "));
      return null;
    case "tool_end":
      onTool?.(`  ${[event["outcome"], event["summary"]].filter(Boolean).join(": ")}`);
      return null;
    case "usage":
      turn.usage = {
        model: typeof event["model"] === "string" ? event["model"] : null,
        inputTokens: numberOrNull(event["input_tokens"]),
        outputTokens: numberOrNull(event["output_tokens"]),
        costUsd: numberOrNull(event["cost_usd"]),
      };
      return null;
    case "citations":
      turn.citations = (event["items"] ?? []) as Citation[];
      return null;
    case "system_note":
      turn.notes.push(String(event["content"] ?? ""));
      return null;
    case "done":
      return { kind: "done", ...settled() };
    case "approval_required":
      return { kind: "waiting", pending: toPending(event), ...settled() };
    case "error":
      return { kind: "error", code: textOr(event["code"], "internal"), message: textOr(event["message"] ?? event["content"], "the turn failed"), ...settled() };
    default:
      return null; // a type added later is ignored
  }
}

export class Runtime {
  readonly #options: Required<RuntimeOptions>;

  constructor(options: RuntimeOptions) {
    this.#options = { retryDelayMs: 500, idleMs: 60_000, cancelGraceMs: 15_000, ...options };
  }

  async #fetch(path: string, init: { method?: string; body?: object; headers?: Record<string, string>; signal?: AbortSignal }): Promise<Response> {
    const headers: Record<string, string> = {
      Authorization: `Bearer ${this.#options.token()}`,
      "X-Domain": this.#options.domain,
      ...init.headers,
    };
    if (init.body) headers["Content-Type"] = "application/json";
    return fetch(this.#options.apiUrl + path, {
      method: init.method ?? "GET",
      headers,
      body: init.body ? JSON.stringify(init.body) : null,
      signal: init.signal ?? AbortSignal.timeout(this.#options.idleMs),
      redirect: "error", // the token goes to the configured address and nowhere else
    });
  }

  async #json(path: string, signal?: AbortSignal): Promise<unknown> {
    let response: Response;
    try {
      response = await this.#fetch(path, signal ? { signal } : {});
    } catch {
      throw new RuntimeUnreachable(`the runtime did not answer ${path.split("/")[1] ?? ""}`);
    }
    if (!response.ok) throw await refusal(response);
    return response.json();
  }

  /** The pause waiting on a conversation, or null. A conversation that does not exist yet is a 404, and nothing waits on it. */
  async pendingApproval(thread: string, signal?: AbortSignal): Promise<Pending | null> {
    try {
      const raw = await this.#json(`/chat/sessions/${encodeURIComponent(thread)}/pending_approval`, signal);
      return raw ? toPending(raw as Record<string, unknown>) : null;
    } catch (error) {
      if (error instanceof RuntimeRefused && error.status === 404) return null;
      throw error;
    }
  }

  /** `GET /v1/runtime`: what this deployment serves. */
  async card(): Promise<{ agents: { id: string }[] }> {
    return (await this.#json("/v1/runtime")) as { agents: { id: string }[] };
  }

  /** Best effort: how the turn ended is read from the turn's own stream. */
  async cancel(thread: string): Promise<void> {
    try {
      const response = await this.#fetch("/chat/cancel", { method: "POST", body: { thread_id: thread } });
      await response.text();
    } catch {
      // nothing to do: the stream being read says whether the turn stopped
    }
  }

  /** Sends a turn or an approval answer and reads it to its end, reading on from the last position if the connection drops. */
  async stream(path: "/chat/stream/queued" | "/chat/resume", body: { thread_id: string; [key: string]: unknown }, options: StreamOptions): Promise<Outcome> {
    const { signal, resend, onTool } = options;
    const turn = { draft: "", text: "", usage: null, citations: [], notes: [] } as Collected & { draft: string };
    if (signal?.aborted) return { kind: "error", code: "cancelled", message: "stopped before it started", ...turn };

    const hard = new AbortController();
    let grace: NodeJS.Timeout | undefined;
    const stop = (): void => {
      void this.cancel(body.thread_id);
      grace = setTimeout(() => hard.abort(), this.#options.cancelGraceMs);
    };
    signal?.addEventListener("abort", stop, { once: true });

    let requestId: string | null = null;
    let position: string | null = null;
    let cancelledAgain = false;
    try {
      for (let attempt = 0; ; attempt += 1) {
        const idle = new AbortController();
        const timer = setTimeout(() => idle.abort(), this.#options.idleMs);
        try {
          const live = AbortSignal.any([hard.signal, idle.signal]);
          const response: Response =
            requestId === null
              ? await this.#fetch(path, { method: "POST", body, signal: live })
              : await this.#fetch(`/chat/stream/${encodeURIComponent(requestId)}`, {
                  headers: position ? { "Last-Event-ID": position } : {},
                  signal: live,
                });
          if (!response.ok) throw await refusal(response);
          requestId = response.headers.get("x-request-id") ?? requestId;
          for await (const frame of frames(response.body ?? emptyBody(), () => timer.refresh())) {
            // A stop that arrived before the turn was queued found nothing to stop.
            if (signal?.aborted && !cancelledAgain) {
              cancelledAgain = true;
              void this.cancel(body.thread_id);
            }
            const outcome = apply(turn, JSON.parse(frame.data) as Event, onTool);
            position = frame.id ?? position; // only once handled, or a drop in between would skip the event
            if (outcome) return outcome;
          }
        } catch (error) {
          if (error instanceof RuntimeRefused) throw error;
          if (hard.signal.aborted) throw new RuntimeUnreachable("the turn was asked to stop and did not say it had");
          if (requestId === null && !resend) throw new RuntimeUnreachable("no answer to the request, which is not safe to send again");
        } finally {
          clearTimeout(timer);
        }
        if (attempt >= 4) throw new RuntimeUnreachable("the answer stream could not be read to its end");
        await sleep(this.#options.retryDelayMs * 2 ** attempt);
      }
    } finally {
      clearTimeout(grace);
      signal?.removeEventListener("abort", stop);
    }
  }
}

async function* emptyBody(): AsyncGenerator<Uint8Array> {}
