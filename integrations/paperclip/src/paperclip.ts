// The three Paperclip API calls the adapter makes, with the run's own token.
import type { Environment } from "./config.js";

export interface Interaction {
  id: string;
  kind: string;
  status: string;
  title?: string | null;
  idempotencyKey?: string | null;
  createdByAgentId?: string | null;
  createdByUserId?: string | null;
  resolvedByUserId?: string | null;
  resolvedByAgentId?: string | null;
  addresseeUserId?: string | null;
  createdAt?: string;
  payload?: Record<string, unknown> | null;
}

export class PaperclipError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

/** Where this Paperclip server is, worked out as its own `buildPaperclipEnv` does. */
export function paperclipBaseUrl(configured: string | null, env: Environment): string {
  let host = (env["PAPERCLIP_LISTEN_HOST"] ?? env["HOST"] ?? "localhost").trim();
  if (!host || host === "0.0.0.0" || host === "::") host = "localhost";
  else if (host.includes(":") && !host.startsWith("[")) host = `[${host}]`;
  const port = env["PAPERCLIP_LISTEN_PORT"] ?? env["PORT"] ?? "3100";
  const url = configured ?? env["PAPERCLIP_API_URL"] ?? env["PAPERCLIP_RUNTIME_API_URL"] ?? `http://${host}:${port}`;
  return url.replace(/\/+$/, "").replace(/\/api$/, "");
}

export class Paperclip {
  constructor(
    readonly baseUrl: string,
    readonly runToken: string,
    readonly runId: string,
  ) {}

  async #call(method: string, path: string, body?: object): Promise<unknown> {
    let response: Response;
    try {
      response = await fetch(`${this.baseUrl}/api${path}`, {
        method,
        headers: {
          Authorization: `Bearer ${this.runToken}`,
          "X-Paperclip-Run-Id": this.runId,
          ...(body ? { "Content-Type": "application/json" } : {}),
        },
        body: body ? JSON.stringify(body) : null,
        signal: AbortSignal.timeout(30_000),
        redirect: "error",
      });
    } catch {
      throw new PaperclipError(0, "Paperclip's API did not answer");
    }
    if (!response.ok) {
      const reply = (await response.json().catch(() => ({}))) as { error?: unknown };
      const why = typeof reply.error === "string" ? reply.error : response.statusText;
      throw new PaperclipError(response.status, `Paperclip refused ${method} ${path}: ${response.status} ${why}`);
    }
    return response.json();
  }

  /** The task's cards, newest first. */
  async interactions(issueId: string): Promise<Interaction[]> {
    const rows = (await this.#call("GET", `/issues/${encodeURIComponent(issueId)}/interactions`)) as Interaction[];
    return [...rows].sort((a, b) => (b.createdAt ?? "").localeCompare(a.createdAt ?? ""));
  }

  async createInteraction(issueId: string, body: object): Promise<Interaction> {
    return (await this.#call("POST", `/issues/${encodeURIComponent(issueId)}/interactions`, body)) as Interaction;
  }

  async updateIssue(issueId: string, body: { status: string; comment: string }): Promise<void> {
    await this.#call("PATCH", `/issues/${encodeURIComponent(issueId)}`, body);
  }
}
