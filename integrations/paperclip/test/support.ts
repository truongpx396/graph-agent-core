// Two fakes over real HTTP: a runtime that checks every token as the front door would and replays the repository's recorded exchanges, and a
// Paperclip that holds cards by the rules its server applies (an idempotency key returns the same card, a new card expires the agent's older
// ones, text fields are trimmed).
import type { AdapterExecutionContext } from "@paperclipai/adapter-utils";
import { generateKeyPairSync, type KeyObject, verify } from "node:crypto";
import { mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { createServer, type IncomingMessage, type Server, type ServerResponse } from "node:http";
import type { AddressInfo } from "node:net";
import { tmpdir } from "node:os";
import path from "node:path";

import { CONFIG_ENV } from "../src/config.js";
import type { Dependencies } from "../src/execute.js";
import type { Interaction } from "../src/paperclip.js";

export const COMPANY = "company-1";
export const AGENT = "agent-1";
export const ISSUE = "issue-1";

export interface Frame {
  id: string;
  data: Record<string, unknown>;
}

export interface Step {
  request: { method: string; path: string; body?: Record<string, unknown> };
  status: number;
  frames?: Frame[];
  json?: unknown;
}

export function recording(name: string): Step[] {
  const file = new URL(`../../../../tests/contract/recordings/${name}.json`, import.meta.url);
  return (JSON.parse(readFileSync(file, "utf8")) as { steps: Step[] }).steps;
}

async function listen(server: Server): Promise<string> {
  await new Promise<void>((done) => server.listen(0, "127.0.0.1", done));
  return `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
}

function close(server: Server): Promise<void> {
  server.closeAllConnections();
  return new Promise((done) => server.close(() => done()));
}

async function bodyOf(request: IncomingMessage): Promise<Record<string, unknown> | null> {
  let text = "";
  for await (const chunk of request) text += chunk;
  return text ? (JSON.parse(text) as Record<string, unknown>) : null;
}

function sendJson(response: ServerResponse, status: number, value: unknown, headers: Record<string, string> = {}): void {
  response.writeHead(status, { "Content-Type": "application/json", ...headers });
  response.end(JSON.stringify(value));
}

export type Reply =
  | { frames: Frame[]; drop?: boolean; hold?: boolean }
  | { json: unknown; status?: number; headers?: Record<string, string> }
  | { hangUp: true };

export interface Seen {
  route: string;
  path: string;
  body: Record<string, unknown> | null;
  headers: IncomingMessage["headers"];
  claims: Record<string, unknown>;
}

export class FakeRuntime {
  readonly seen: Seen[] = [];
  url = "";
  /** What `pending_approval` answers for a thread; absent means nothing waits. */
  readonly pending = new Map<string, unknown>();
  readonly #queued = new Map<string, Reply[]>();
  readonly #held: ServerResponse[] = [];
  readonly #server = createServer((request, response) => void this.#handle(request, response));

  constructor(readonly publicKey: KeyObject) {}

  async start(): Promise<void> {
    this.url = await listen(this.#server);
  }

  stop(): Promise<void> {
    return close(this.#server);
  }

  /** The next answers to a route, in order. */
  reply(route: string, ...replies: Reply[]): void {
    this.#queued.set(route, [...(this.#queued.get(route) ?? []), ...replies]);
  }

  requests(route: string): Seen[] {
    return this.seen.filter((request) => request.route === route);
  }

  /** Ends the streams held open, as a cancelled turn does. */
  release(frames: Frame[]): void {
    for (const response of this.#held.splice(0)) {
      response.end(frames.map(sse).join(""));
    }
  }

  #claims(request: IncomingMessage): Record<string, unknown> | null {
    const [header, payload, signature] = (request.headers.authorization ?? "").replace(/^Bearer /, "").split(".");
    if (!header || !payload || !signature) return null;
    if (!verify("sha256", Buffer.from(`${header}.${payload}`), this.publicKey, Buffer.from(signature, "base64url"))) return null;
    return JSON.parse(Buffer.from(payload, "base64url").toString()) as Record<string, unknown>;
  }

  async #handle(request: IncomingMessage, response: ServerResponse): Promise<void> {
    const url = new URL(request.url ?? "/", this.url);
    const route = `${request.method} ${url.pathname
      .replace(/^\/chat\/sessions\/[^/]+\//, "/chat/sessions/{id}/")
      .replace(/^\/chat\/stream\/(?!queued$)[^/]+$/, "/chat/stream/{id}")}`;
    const body = await bodyOf(request);
    const open = url.pathname.startsWith("/health");
    const claims = this.#claims(request);
    this.seen.push({ route, path: url.pathname, body, headers: request.headers, claims: claims ?? {} });
    if (!open && !claims) return sendJson(response, 401, { code: "bad_signature", message: "refused" });

    const queued = this.#queued.get(route);
    const reply = queued?.length ? queued.shift() : undefined;
    if (!reply) {
      if (route === "GET /chat/sessions/{id}/pending_approval") {
        const waiting = this.pending.get(url.pathname.split("/")[3] ?? "");
        return sendJson(response, waiting ? 200 : 404, waiting ?? { code: "not_found", message: "session not found" });
      }
      return sendJson(response, 500, { code: "unscripted", message: `nothing scripted for ${route}` });
    }
    if ("json" in reply) return sendJson(response, reply.status ?? 200, reply.json, reply.headers);
    if ("hangUp" in reply) return void response.destroy(); // the request arrived and no answer ever will
    response.writeHead(200, { "Content-Type": "text/event-stream", "X-Request-Id": "req-1" });
    response.write(": keepalive\n\n");
    for (const frame of reply.frames) response.write(sse(frame));
    if (reply.hold) this.#held.push(response);
    else if (reply.drop) setTimeout(() => response.destroy(), 20);
    else response.end();
  }
}

export const sse = (frame: Frame): string => `id: ${frame.id}\ndata: ${JSON.stringify(frame.data)}\n\n`;

export const frames = (...events: Record<string, unknown>[]): Frame[] => events.map((data, index) => ({ id: `${index + 1}-0`, data }));

export class FakePaperclip {
  url = "";
  readonly cards: Interaction[] = [];
  readonly updates: Record<string, unknown>[] = [];
  /** Set to refuse every change, as for an agent without the permission. */
  refuse: { status: number; error: string } | null = null;
  readonly #server = createServer((request, response) => void this.#handle(request, response));
  #made = 0;

  async start(): Promise<void> {
    this.url = await listen(this.#server);
  }

  stop(): Promise<void> {
    return close(this.#server);
  }

  /** What a person does with a card in Paperclip's page. */
  decide(card: Interaction, status: "accepted" | "rejected", by: string, relayedBy: string | null = null): void {
    Object.assign(card, { status, resolvedByUserId: by, resolvedByAgentId: relayedBy });
  }

  async #handle(request: IncomingMessage, response: ServerResponse): Promise<void> {
    const body = await bodyOf(request);
    if (!request.headers.authorization?.startsWith("Bearer ")) return sendJson(response, 401, { error: "no token" });
    if (request.method !== "GET" && !request.headers["x-paperclip-run-id"]) return sendJson(response, 400, { error: "no run id" });
    const route = `${request.method} ${request.url}`;
    if (route === `GET /api/issues/${ISSUE}/interactions`) return sendJson(response, 200, this.cards);
    if (this.refuse) return sendJson(response, this.refuse.status, { error: this.refuse.error });
    if (route === `PATCH /api/issues/${ISSUE}`) {
      this.updates.push(body ?? {});
      return sendJson(response, 200, {});
    }
    if (route !== `POST /api/issues/${ISSUE}/interactions` || !body) return sendJson(response, 404, { error: "no such route" });
    const existing = this.cards.find((card) => card.idempotencyKey === body["idempotencyKey"]);
    if (existing) return sendJson(response, 200, existing);
    for (const card of this.cards) if (card.status === "pending") card.status = "expired";
    this.#made += 1;
    const payload = body["payload"] as Record<string, unknown>;
    const card: Interaction = {
      id: `card-${this.#made}`,
      kind: String(body["kind"]),
      status: "pending",
      title: String(body["title"]).trim(),
      idempotencyKey: String(body["idempotencyKey"]),
      createdByAgentId: AGENT,
      createdByUserId: null,
      addresseeUserId: String(body["addresseeUserId"]),
      createdAt: new Date(Date.UTC(2026, 0, 1, 0, 0, this.#made)).toISOString(),
      payload: {
        ...payload,
        prompt: String(payload["prompt"]).trim(),
        acceptLabel: String(payload["acceptLabel"]).trim(),
        rejectLabel: String(payload["rejectLabel"]).trim(),
      },
    };
    this.cards.unshift(card);
    return sendJson(response, 201, card);
  }
}

export interface Keys {
  publicKey: KeyObject;
  privatePem: string;
}

export function keys(modulusLength = 2048): Keys {
  const pair = generateKeyPairSync("rsa", { modulusLength });
  return { publicKey: pair.publicKey, privatePem: pair.privateKey.export({ type: "pkcs8", format: "pem" }) as string };
}

/** A directory holding the operator's configuration file and the platform's key. */
export function hostFile(config: Record<string, unknown>, privatePem: string): string {
  const directory = mkdtempSync(path.join(tmpdir(), "gac-adapter-"));
  writeFileSync(path.join(directory, "key.pem"), privatePem, { mode: 0o600 });
  const file = path.join(directory, "adapter.json");
  writeFileSync(file, JSON.stringify(config));
  return file;
}

export const hostConfig = (apiUrl: string, extra: Record<string, unknown> = {}): Record<string, unknown> => ({
  api_url: apiUrl,
  audience: "https://agents.example.com",
  platform: "paperclip",
  private_key_file: "key.pem",
  companies: { [COMPANY]: { tenant: "north", domains: ["support"] } },
  ...extra,
});

export function runToken(user: string | null): string {
  const claims = { sub: AGENT, company_id: COMPANY, ...(user ? { responsible_user_id: user } : {}) };
  return `x.${Buffer.from(JSON.stringify(claims)).toString("base64url")}.y`;
}

export interface World {
  runtime: FakeRuntime;
  paperclip: FakePaperclip;
  dependencies: Dependencies;
  stop(): Promise<void>;
}

export async function world(extra: Record<string, unknown> = {}): Promise<World> {
  const { publicKey, privatePem } = keys();
  const runtime = new FakeRuntime(publicKey);
  const paperclip = new FakePaperclip();
  await Promise.all([runtime.start(), paperclip.start()]);
  const env = { [CONFIG_ENV]: hostFile(hostConfig(runtime.url, extra), privatePem), PAPERCLIP_API_URL: paperclip.url };
  return {
    runtime,
    paperclip,
    dependencies: { env, timing: { retryDelayMs: 5, idleMs: 2000, cancelGraceMs: 500 } },
    stop: async () => void (await Promise.all([runtime.stop(), paperclip.stop()])),
  };
}

export interface RunOptions {
  runId?: string;
  user?: string | null;
  comments?: { body: string; authorType?: string; authorId?: string }[];
  context?: Record<string, unknown>;
  session?: Record<string, unknown> | null | undefined;
  config?: Record<string, unknown>;
  signal?: AbortSignal;
}

export function run(options: RunOptions = {}): AdapterExecutionContext & { logs: string[] } {
  const logs: string[] = [];
  return {
    logs,
    runId: options.runId ?? "run-1",
    agent: { id: AGENT, companyId: COMPANY, name: "Support agent", adapterType: "graph_agent_core", adapterConfig: {} },
    runtime: { sessionId: null, sessionParams: options.session ?? null, sessionDisplayId: null, taskKey: ISSUE },
    config: options.config ?? {},
    context: {
      issueId: ISSUE,
      paperclipIssue: { id: ISSUE, identifier: "PAP-1", title: "VPN is down", description: "Open a ticket for it." },
      paperclipWake: { comments: options.comments ?? [] },
      ...options.context,
    },
    onLog: async (_stream, chunk) => void logs.push(chunk),
    authToken: runToken(options.user === undefined ? "user-a" : options.user),
    ...(options.signal ? { signal: options.signal } : {}),
  };
}

export const finalText = (result: { resultJson?: Record<string, unknown> | null }): string =>
  ((result.resultJson?.["finalResponse"] as { text?: string } | undefined)?.text ?? "") as string;
