// One Paperclip run: deliver an approval its person gave, or else send what is new on the task, and report how it ended.
import type { AdapterExecutionContext, AdapterExecutionResult } from "@paperclipai/adapter-utils";

import { buildCard, decisionOf, ourCard, sameCard } from "./cards.js";
import { ConfigError, type Environment, loadSettings, type Settings } from "./config.js";
import { composeMessage, type Issue, issueOf, newComments, safeMarkdown, taskHash, withSources } from "./message.js";
import { Paperclip, paperclipBaseUrl, PaperclipError } from "./paperclip.js";
import { type Outcome, type Pending, Runtime, type RuntimeOptions, RuntimeRefused, RuntimeUnreachable, type Usage } from "./runtime.js";
import { responsibleUser, signToken, threadId, USER_ID } from "./token.js";

/** Paperclip's user in its mode without sign-in: whoever reaches the server, an agent's own process included where Paperclip cannot tell. */
const LOCAL_USER = "local-board";
const CARDS_LOOKED_AT = 10;
const TRANSIENT_CODES = new Set(["thread_busy", "worker_unreachable", "worker_lost", "budget_check_unavailable"]);

export interface Dependencies {
  env: Environment;
  timing?: Pick<RuntimeOptions, "retryDelayMs" | "idleMs" | "cancelGraceMs">;
}

type Result = AdapterExecutionResult;

/** One person's side of the runtime, for one task. */
interface Conversation {
  user: string;
  runtime: Runtime;
  thread: string;
}

const base = { signal: null, timedOut: false, provider: "graph-agent-core" } as const;

function answered(text: string, extra: Partial<Result> = {}): Result {
  const safe = safeMarkdown(text);
  return { ...base, exitCode: 0, summary: safe.slice(0, 500), resultJson: { finalResponse: { disposition: "final", text: safe } }, ...extra };
}

function failed(message: string, code: string, extra: Partial<Result> = {}): Result {
  return { ...base, exitCode: 1, errorMessage: safeMarkdown(message), errorCode: code, ...extra };
}

const stopped = (): Result => failed("The run was stopped, and so was the turn.", "cancelled", { signal: "SIGTERM" });

function failureOf(error: unknown): Result {
  const transient = { errorFamily: "transient_upstream" } as const;
  const configuration = { errorFamily: "configuration" } as const;
  if (error instanceof ConfigError) return failed(error.message, "gac_configuration", configuration);
  if (error instanceof RuntimeUnreachable) return failed(error.message, "runtime_unreachable", transient);
  if (error instanceof RuntimeRefused) {
    const message = `The runtime refused the request: ${error.code}: ${error.message}`;
    if (error.status === 429) {
      const retryNotBefore = error.retryAfterSec ? new Date(Date.now() + error.retryAfterSec * 1000).toISOString() : null;
      return failed(message, error.code, { ...transient, retryNotBefore });
    }
    if (error.status >= 500) return failed(message, error.code, transient);
    return failed(message, error.code, error.status === 401 || error.status === 403 ? configuration : {});
  }
  if (error instanceof PaperclipError) {
    return failed(error.message, "paperclip_api", error.status === 0 || error.status >= 500 ? transient : configuration);
  }
  return failed(`The adapter failed: ${error instanceof Error ? error.message : "unknown error"}`, "adapter_error");
}

const titles = (pending: Pending): string => pending.items.map((item) => item.title).join("; ");
const waitingText = (pending: Pending): string => `Waiting for your approval: ${titles(pending)}. Answer the card on this task.`;

/** `null` means unknown, never zero, so nothing is reported for it. */
function spent(usage: Usage | null): Partial<Result> {
  if (!usage) return {};
  const counted =
    usage.inputTokens !== null && usage.outputTokens !== null
      ? { usage: { inputTokens: usage.inputTokens, outputTokens: usage.outputTokens }, usageBasis: "per_run" as const }
      : {};
  const cost = usage.costUsd === null ? { costStatus: "unpriced" as const } : { costUsd: usage.costUsd, costStatus: "reported" as const };
  return { ...counted, ...cost, model: usage.model };
}

class Run {
  readonly #signal: AbortSignal;
  readonly #deadline: AbortSignal;
  readonly #paperclip: Paperclip;

  constructor(
    readonly ctx: AdapterExecutionContext,
    readonly settings: Settings,
    readonly issue: Issue,
    runToken: string,
    readonly dependencies: Dependencies,
  ) {
    this.#deadline = AbortSignal.timeout(settings.timeoutSec * 1000);
    this.#signal = ctx.signal ? AbortSignal.any([ctx.signal, this.#deadline]) : this.#deadline;
    this.#paperclip = new Paperclip(paperclipBaseUrl(settings.paperclipApiUrl, dependencies.env), runToken, ctx.runId);
  }

  #log(line: string): void {
    // A log line that cannot be written must not become an unhandled rejection: that would end the Paperclip server.
    this.ctx.onLog("stdout", `[graph-agent-core] ${line}\n`).catch(() => undefined);
  }

  #conversation(user: string): Conversation {
    const { settings, ctx, issue } = this;
    const runtime = new Runtime({
      apiUrl: settings.apiUrl,
      domain: settings.domain,
      token: () => signToken({ platform: settings.platform, audience: settings.audience, tenant: settings.tenant, user, key: settings.privateKey }),
      ...this.dependencies.timing,
    });
    return { user, runtime, thread: threadId({ companyId: ctx.agent.companyId, agentId: ctx.agent.id, issueId: issue.id, user, domain: settings.domain }) };
  }

  /** Whether a pause of this person's can be answered by this person. Where it cannot, turns are sent `unattended`. */
  #canAsk(user: string): boolean {
    return this.settings.approvals === "ask" && (user !== LOCAL_USER || this.settings.allowLocalTrusted);
  }

  #session(thread: string, extra: Record<string, unknown> = {}): Partial<Result> {
    return { sessionParams: { sessionId: thread, task: taskHash(this.issue), ...extra }, sessionDisplayId: thread };
  }

  async #ensureCard(pending: Pending, user: string): Promise<void> {
    if (!pending.approvalId) throw new Error("the runtime's pause has no approval_id, so an answer could not be tied to it");
    const card = buildCard(pending, { approvalId: pending.approvalId, runId: this.ctx.runId, user });
    const open = (await this.#paperclip.interactions(this.issue.id)).some((row) => {
      const ref = ourCard(row, this.ctx.agent.id);
      return row.status === "pending" && ref?.approvalId === pending.approvalId && ref.user === user && sameCard(row, card);
    });
    if (!open) await this.#paperclip.createInteraction(this.issue.id, card);
  }

  /** The newest card of each pause that its person answered, passed on to the runtime if that pause still waits. */
  async deliverDecision(): Promise<Result | null> {
    const seen = new Set<string>();
    for (const row of await this.#paperclip.interactions(this.issue.id)) {
      const ref = ourCard(row, this.ctx.agent.id);
      if (!ref || seen.has(`${ref.approvalId} ${ref.user}`)) continue;
      if (seen.size >= CARDS_LOOKED_AT) break;
      seen.add(`${ref.approvalId} ${ref.user}`);
      const decision = decisionOf(row, ref.user);
      if (!decision || !USER_ID.test(ref.user) || !this.#canAsk(ref.user)) continue;
      const conversation = this.#conversation(ref.user);
      const pending = await conversation.runtime.pendingApproval(conversation.thread, this.#signal);
      if (pending?.approvalId !== ref.approvalId || !pending.resumable) continue;
      if (!sameCard(row, buildCard(pending, ref))) {
        await this.#paperclip.createInteraction(this.issue.id, buildCard(pending, { ...ref, runId: this.ctx.runId }));
        return answered(
          "The card you answered does not describe what is waiting, so nothing was approved or declined. Answer the new card.",
          this.#session(conversation.thread),
        );
      }
      this.#log(`passing on the ${decision === "approve" ? "approval" : "refusal"} of ${ref.approvalId}`);
      this.ctx.onDispatch?.();
      const outcome = await conversation.runtime.stream(
        "/chat/resume",
        { thread_id: conversation.thread, approved: decision === "approve", approval_id: ref.approvalId },
        { resend: false, signal: this.#signal, onTool: (line) => this.#log(line) },
      );
      const unsent = newComments(this.ctx.context, this.ctx.agent.id).length > 0;
      return this.#finish(outcome, conversation, {
        declined: decision === "decline",
        note: unsent ? "Your new comment was not sent to the agent: comment again." : "",
      });
    }
    return null;
  }

  async turn(runToken: string): Promise<Result> {
    const user = responsibleUser(runToken);
    if (!user || !USER_ID.test(user)) {
      return failed(
        user
          ? "Paperclip's id for the responsible user holds characters the runtime does not take"
          : "Paperclip named no responsible user for this run, and the agent acts only for a person",
        "gac_no_user",
        { errorFamily: "configuration" },
      );
    }
    const conversation = this.#conversation(user);
    const comments = newComments(this.ctx.context, this.ctx.agent.id);
    const waiting = await conversation.runtime.pendingApproval(conversation.thread, this.#signal);
    if (waiting) return this.#stillWaiting(waiting, conversation, comments.length > 0);

    // A card's answer wakes the task too. If it was not for us to deliver, the task itself must not be sent a second time.
    if (this.ctx.context["interactionId"] && comments.length === 0) {
      return answered("That decision needed nothing more: there was nothing new to send to the agent.");
    }
    const session = this.ctx.runtime.sessionParams;
    const resumed = session?.["sessionId"] === conversation.thread;
    const includeTask = !resumed || session["task"] !== taskHash(this.issue) || session["unfinished"] === true;
    const message = composeMessage(this.issue, includeTask, comments, this.ctx.context["paperclipTaskMarkdown"]);
    if (message === null) return answered("Nothing new since the last answer: add a comment to ask something.");

    this.ctx.onDispatch?.();
    const unfinished = this.#session(conversation.thread, { unfinished: true });
    const note =
      this.settings.approvals === "ask" && !this.#canAsk(user)
        ? "Anything that needs an approval was declined: Paperclip has no sign-in here (local trusted mode), so no approval can be tied to a person."
        : "";
    try {
      const outcome = await conversation.runtime.stream(
        "/chat/stream/queued",
        { thread_id: conversation.thread, message, replay_key: this.ctx.runId, ...(this.#canAsk(user) ? {} : { unattended: true }) },
        { resend: true, signal: this.#signal, onTool: (line) => this.#log(line) },
      );
      const result = await this.#finish(outcome, conversation, { declined: false, note });
      return result.exitCode === 0 ? result : { ...unfinished, ...result };
    } catch (error) {
      // Marked so the next run sends the task again: nothing says this one's message was dealt with.
      return { ...(this.ctx.signal?.aborted ? stopped() : failureOf(error)), ...unfinished };
    }
  }

  async #stillWaiting(pending: Pending, conversation: Conversation, newComment: boolean): Promise<Result> {
    if (!pending.resumable || !this.#canAsk(conversation.user)) {
      await conversation.runtime.cancel(conversation.thread);
      const why = pending.resumable ? "this agent may no longer ask for approvals" : "it can no longer be answered since the runtime was updated";
      return answered(`An approval was waiting, but ${why}. It was cancelled and nothing ran. Comment again to retry.`, this.#session(conversation.thread, { unfinished: true }));
    }
    await this.#ensureCard(pending, conversation.user);
    const unsent = newComment ? " Your new comment was not sent to the agent: answer the card first, then comment again." : "";
    return answered(waitingText(pending) + unsent, this.#session(conversation.thread));
  }

  /** Whether another pause on this task still waits for its card: Paperclip takes no answer on a closed task. */
  async #othersWaiting(): Promise<boolean> {
    if (this.settings.approvals !== "ask") return false;
    for (const row of await this.#paperclip.interactions(this.issue.id)) {
      const ref = row.status === "pending" ? ourCard(row, this.ctx.agent.id) : null;
      if (!ref || !USER_ID.test(ref.user)) continue;
      const other = this.#conversation(ref.user);
      if ((await other.runtime.pendingApproval(other.thread))?.approvalId === ref.approvalId) return true;
    }
    return false;
  }

  async #finish(outcome: Outcome, conversation: Conversation, how: { declined: boolean; note: string }): Promise<Result> {
    const { thread, user, runtime } = conversation;
    if (outcome.kind === "error") return this.#turnError(outcome, conversation);
    if (outcome.kind === "waiting") {
      if (!this.#canAsk(user)) {
        await runtime.cancel(thread);
        return answered("The agent asked for an approval that cannot be given here. Nothing ran.", this.#session(thread));
      }
      await this.#ensureCard(outcome.pending, user);
      const text = [outcome.text.trim(), waitingText(outcome.pending), how.note].filter(Boolean).join("\n\n");
      return answered(text, this.#session(thread));
    }
    const text = [withSources(outcome.text, outcome.citations, outcome.notes), how.note].filter(Boolean).join("\n\n") || "The agent finished without an answer.";
    if (this.settings.statusWhenAnswered === "done") {
      try {
        if (!(await this.#othersWaiting())) {
          await this.#paperclip.updateIssue(this.issue.id, { status: how.declined ? "blocked" : "done", comment: safeMarkdown(text) });
        }
      } catch (error) {
        // The answer still reaches the task as the run's final response.
        this.#log(`the task's status was not changed: ${error instanceof Error ? error.message : "unknown error"}`);
      }
    }
    return answered(text, { ...this.#session(thread), ...spent(outcome.usage) });
  }

  async #turnError(outcome: Outcome & { kind: "error" }, conversation: Conversation): Promise<Result> {
    const { code, message } = outcome;
    if (code === "pending_approval" || code === "approval_superseded" || code === "checkpoint_lost") {
      const waiting = await conversation.runtime.pendingApproval(conversation.thread);
      if (waiting) return this.#stillWaiting(waiting, conversation, code === "pending_approval");
      if (code !== "pending_approval") return answered("Nothing was decided: that approval was no longer waiting.", this.#session(conversation.thread));
    }
    if (this.ctx.signal?.aborted) return stopped();
    if (this.#deadline.aborted) return failed(`No answer within ${this.settings.timeoutSec} seconds, so the turn was stopped.`, "adapter_timeout", { timedOut: true });
    if (code === "timeout") return failed(message, "runtime_timeout", { timedOut: true });
    return failed(message, code, TRANSIENT_CODES.has(code) ? { errorFamily: "transient_upstream" } : {});
  }
}

export async function execute(ctx: AdapterExecutionContext, dependencies: Dependencies): Promise<Result> {
  try {
    const issue = issueOf(ctx.context);
    if (!issue) return { ...base, exitCode: 0, summary: "This run has no task, so there was nothing to ask the agent." };
    const settings = await loadSettings(ctx.agent.companyId, ctx.config, dependencies.env);
    if (!ctx.authToken) {
      return failed("Paperclip gave this run no token: set PAPERCLIP_AGENT_JWT_SECRET (or BETTER_AUTH_SECRET) on its server.", "gac_no_run_token", {
        errorFamily: "configuration",
      });
    }
    await ctx.onCancellationReady?.();
    const run = new Run(ctx, settings, issue, ctx.authToken, dependencies);
    const delivered = settings.approvals === "ask" ? await run.deliverDecision() : null;
    return delivered ?? (await run.turn(ctx.authToken));
  } catch (error) {
    // A stop that cut a request short is not a failure to try again.
    return ctx.signal?.aborted ? stopped() : failureOf(error);
  }
}
