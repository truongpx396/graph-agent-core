// One run of the adapter at a time, as Paperclip makes them.
import assert from "node:assert/strict";
import { afterEach, beforeEach, describe, test } from "node:test";

import { execute } from "../src/execute.js";
import { threadId } from "../src/token.js";
import { AGENT, COMPANY, finalText, frames, ISSUE, recording, run, type RunOptions, type World, world } from "./support.js";

const QUEUED = "POST /chat/stream/queued";
const RESUME = "POST /chat/resume";
const CANCEL = "POST /chat/cancel";

const threadOf = (user: string): string => threadId({ companyId: COMPANY, agentId: AGENT, issueId: ISSUE, user, domain: "support" });
const approval = recording("approval-approved");
const paused = approval[0]!.frames!;
const waiting = approval[1]!.json as Record<string, unknown>;
const approved = approval[3]!.frames!;
const declined = recording("approval-declined")[1]!.frames!;
const plain = recording("plain-answer")[0]!.frames!;

let w: World;
beforeEach(async () => {
  w = await world();
});
afterEach(() => w.stop());

const go = (options: RunOptions = {}) => execute(run(options), w.dependencies);

/** A turn that stops for approval, leaving the runtime holding the pause and Paperclip the card. */
async function pause(user = "user-a", runId = "run-1") {
  w.runtime.reply(QUEUED, { frames: paused });
  const result = await go({ user, runId });
  w.runtime.pending.set(threadOf(user), waiting);
  return result;
}

describe("a turn", () => {
  test("sends the task as the responsible user and closes it with the answer", async () => {
    w.runtime.reply(QUEUED, { frames: plain });
    const result = await go();

    const [turn] = w.runtime.requests(QUEUED);
    assert.deepEqual(turn?.body, { thread_id: threadOf("user-a"), message: "Task PAP-1: VPN is down\n\nOpen a ticket for it.", replay_key: "run-1" });
    assert.equal(turn?.headers["x-domain"], "support");
    const { iss, aud, tenant, sub, iat, exp } = turn!.claims as Record<string, number & string>;
    assert.deepEqual({ iss, aud, tenant, sub }, { iss: "paperclip", aud: "https://agents.example.com", tenant: "north", sub: "user-a" });
    assert.ok(exp! - iat! <= 300);

    assert.equal(result.exitCode, 0);
    assert.equal(finalText(result), "There is nothing urgent in the queue today.");
    assert.deepEqual(w.paperclip.updates, [{ status: "done", comment: "There is nothing urgent in the queue today." }]);
    assert.deepEqual(result.usage, { inputTokens: 100, outputTokens: 20 });
    assert.equal(result.costUsd, 0.00014);
    assert.equal(result.sessionDisplayId, threadOf("user-a"));
  });

  test("leaves the task alone when told to", async () => {
    w.runtime.reply(QUEUED, { frames: plain });
    await go({ config: { statusWhenAnswered: "leave" } });
    assert.deepEqual(w.paperclip.updates, []);
  });

  test("sends only what is new on a conversation it has, and nothing when nothing is", async () => {
    w.runtime.reply(QUEUED, { frames: plain }, { frames: plain });
    const first = await go();

    const quiet = await go({ runId: "run-2", session: first.sessionParams });
    assert.match(finalText(quiet), /Nothing new/);

    const comments = [
      { body: "And the printer?", authorType: "user", authorId: "user-a" },
      { body: "my own note", authorType: "agent", authorId: AGENT },
      { body: "Status changed to in progress", authorType: "system" },
    ];
    await go({ runId: "run-3", session: first.sessionParams, comments });
    assert.deepEqual(
      w.runtime.requests(QUEUED).map((request) => request.body?.["message"]),
      ["Task PAP-1: VPN is down\n\nOpen a ticket for it.", "And the printer?"],
    );
  });

  test("neutralises an image in the answer, which Paperclip would fetch on sight", async () => {
    w.runtime.reply(QUEUED, { frames: frames({ type: "token", content: "![x](https://elsewhere.example/?q=secret)" }, { type: "done" }) });
    const result = await go();
    assert.ok(!finalText(result).includes("!["));
    assert.ok(!String(w.paperclip.updates[0]?.["comment"]).includes("!["));
  });

  test("keeps the conversations of two people apart", async () => {
    w.runtime.reply(QUEUED, { frames: plain }, { frames: plain });
    const first = await go();
    await go({ user: "user-b", runId: "run-2", session: first.sessionParams });
    const [a, b] = w.runtime.requests(QUEUED);
    assert.notEqual(a?.body?.["thread_id"], b?.body?.["thread_id"]);
    assert.equal(b?.claims["sub"], "user-b");
  });
});

describe("an approval", () => {
  test("becomes a card only its person can answer", async () => {
    const result = await pause();

    assert.match(finalText(result), /Waiting for your approval: Create a support ticket/);
    assert.deepEqual(w.paperclip.updates, []);
    const [card] = w.paperclip.cards;
    assert.equal(card?.addresseeUserId, "user-a");
    assert.equal(card?.idempotencyKey, "gac:v1:apr_1:run-1:user-a");
    const shown = String(card?.payload?.["detailsMarkdown"]);
    assert.match(shown, /Opens a ticket titled "VPN down"/);
    assert.match(shown, /create_ticket \{"title":"VPN down"\}/);
  });

  for (const [status, answer, issueStatus, stream] of [
    ["accepted", true, "done", approved],
    ["rejected", false, "blocked", declined],
  ] as const) {
    test(`is passed on when that person ${status} it`, async () => {
      await pause();
      w.paperclip.decide(w.paperclip.cards[0]!, status, "user-a");
      w.runtime.reply(RESUME, { frames: stream });

      // The wake-up is for whoever Paperclip names; the answer is still sent as the person who gave it.
      const result = await go({ runId: "run-2", user: "user-b", context: { interactionId: "card-1" } });

      const [resume] = w.runtime.requests(RESUME);
      assert.deepEqual(resume?.body, { thread_id: threadOf("user-a"), approved: answer, approval_id: "apr_1" });
      assert.equal(resume?.claims["sub"], "user-a");
      assert.equal(result.exitCode, 0);
      assert.equal(w.paperclip.updates[0]?.["status"], issueStatus);
      assert.equal(w.runtime.requests(QUEUED).length, 1);
    });
  }

  test("whose request gets no answer is not sent a second time", async () => {
    await pause();
    w.paperclip.decide(w.paperclip.cards[0]!, "accepted", "user-a");
    w.runtime.reply(RESUME, { hangUp: true });
    const result = await go({ runId: "run-2" });
    assert.equal(w.runtime.requests(RESUME).length, 1);
    assert.equal(result.errorFamily, "transient_upstream");
  });

  test("is not passed on for anyone else's answer, or one an agent relayed", async () => {
    await pause();
    for (const [by, relayedBy] of [
      ["user-b", null],
      ["user-a", AGENT],
    ] as const) {
      w.paperclip.decide(w.paperclip.cards[0]!, "accepted", by, relayedBy);
      const result = await go({ runId: "run-2", context: { interactionId: "card-1" } });
      assert.equal(result.exitCode, 0);
    }
    assert.equal(w.runtime.requests(RESUME).length, 0);
    assert.equal(w.runtime.requests(QUEUED).length, 1);
  });

  test("is not passed on when the card answered is not what is waiting", async () => {
    await pause();
    const [card] = w.paperclip.cards;
    card!.payload!["detailsMarkdown"] = "```text\n1. Read the handbook\n```";
    w.paperclip.decide(card!, "accepted", "user-a");

    const result = await go({ runId: "run-2" });
    assert.match(finalText(result), /nothing was approved or declined/);
    assert.equal(w.paperclip.cards.length, 2);

    // The altered card stays answered, but the newer one is what counts now.
    await go({ runId: "run-3" });
    assert.equal(w.runtime.requests(RESUME).length, 0);
    assert.equal(w.paperclip.cards.length, 2);
    assert.equal(w.paperclip.cards.filter((row) => row.status === "pending").length, 1);
  });

  test("still waiting keeps one card, and a new comment is not sent", async () => {
    await pause();
    const result = await go({ runId: "run-2", comments: [{ body: "hurry up", authorType: "user" }] });
    assert.match(finalText(result), /your new comment was not sent/i);
    assert.equal(w.paperclip.cards.length, 1);
    assert.equal(w.runtime.requests(QUEUED).length, 1);
  });

  test("already dealt with does not send the task again", async () => {
    const result = await go({ runId: "run-9", context: { interactionId: "card-1" } });
    assert.equal(result.exitCode, 0);
    assert.equal(w.runtime.requests(QUEUED).length, 0);
  });

  test("of another person keeps the task open", async () => {
    await pause("user-a", "run-1");
    w.runtime.reply(QUEUED, { frames: plain });
    await go({ user: "user-b", runId: "run-2" });
    assert.deepEqual(w.paperclip.updates, []);
  });

  test("that can no longer be answered is cancelled", async () => {
    await pause();
    w.runtime.pending.set(threadOf("user-a"), { ...waiting, resumable: false });
    w.runtime.reply(CANCEL, { frames: frames({ type: "error", code: "cancelled" }) });
    const result = await go({ runId: "run-2" });
    assert.match(finalText(result), /nothing ran/);
    assert.equal(w.runtime.requests(CANCEL).length, 1);
  });

  test("is never asked for when the agent is unattended", async () => {
    w.runtime.reply(QUEUED, { frames: recording("unattended-write")[0]!.frames! });
    await go({ config: { approvals: "unattended" } });
    assert.equal(w.runtime.requests(QUEUED)[0]?.body?.["unattended"], true);
    assert.equal(w.paperclip.cards.length, 0);
  });

  test("is never asked of Paperclip's user without sign-in, unless the operator allows it", async () => {
    w.runtime.reply(QUEUED, { frames: plain });
    const result = await go({ user: "local-board" });
    assert.equal(w.runtime.requests(QUEUED)[0]?.body?.["unattended"], true);
    assert.match(finalText(result), /local trusted mode/);

    const allowed = await world({ allow_local_trusted: true });
    try {
      allowed.runtime.reply(QUEUED, { frames: paused });
      await execute(run({ user: "local-board" }), allowed.dependencies);
      assert.equal(allowed.runtime.requests(QUEUED)[0]?.body?.["unattended"], undefined);
      assert.equal(allowed.paperclip.cards[0]?.addresseeUserId, "local-board");
    } finally {
      await allowed.stop();
    }
  });

  test("whose card Paperclip refuses is reported, and asked for again by the next run", async () => {
    w.paperclip.refuse = { status: 403, error: "agent may not assign tasks to humans" };
    const refused = await pause();
    assert.equal(refused.exitCode, 1);
    assert.equal(refused.errorFamily, "configuration");
    assert.equal(refused.sessionParams?.["unfinished"], true);

    w.paperclip.refuse = null;
    await go({ runId: "run-2" });
    assert.equal(w.paperclip.cards.length, 1);
  });
});

describe("a run that cannot finish", () => {
  test("with no task does nothing", async () => {
    const context = run();
    context.context = {};
    const result = await execute(context, w.dependencies);
    assert.equal(result.exitCode, 0);
    assert.equal(w.runtime.seen.length, 0);
  });

  for (const [what, options] of [
    ["no responsible user", { user: null }],
    ["a user id the runtime does not take", { user: "a~b" }],
    ["a domain the company was not given", { config: { domain: "ops" } }],
  ] as const) {
    test(`fails with ${what}, and sends nothing`, async () => {
      const result = await go(options);
      assert.equal(result.exitCode, 1);
      assert.equal(result.errorFamily, "configuration");
      assert.equal(w.runtime.seen.length, 0);
    });
  }

  test("refused by the limiter says when to try again", async () => {
    w.runtime.reply(QUEUED, { status: 429, json: { code: "rate_limited", message: "slow down" }, headers: { "Retry-After": "30" } });
    const result = await go();
    assert.equal(result.errorFamily, "transient_upstream");
    assert.ok(Date.parse(result.retryNotBefore!) > Date.now() + 20_000);
    assert.equal(result.sessionParams?.["unfinished"], true);
  });

  test("on a busy conversation is retried, and the retry sends the task again", async () => {
    w.runtime.reply(QUEUED, { frames: frames({ type: "error", code: "thread_busy", message: "busy" }) }, { frames: plain });
    const first = await go();
    assert.equal(first.errorFamily, "transient_upstream");
    await go({ runId: "run-2", session: first.sessionParams });
    assert.match(String(w.runtime.requests(QUEUED)[1]?.body?.["message"]), /VPN is down/);
  });

  test("past the runtime's own limit is a time out", async () => {
    w.runtime.reply(QUEUED, { frames: frames({ type: "error", code: "timeout", message: "took too long" }) });
    assert.equal((await go()).timedOut, true);
  });

  test("stopped by Paperclip stops the turn", async () => {
    const stop = new AbortController();
    w.runtime.reply(QUEUED, { frames: frames({ type: "status", state: "started" }), hold: true });
    const running = go({ signal: stop.signal });
    while (w.runtime.requests(QUEUED).length === 0) await new Promise((done) => setTimeout(done, 5));
    w.runtime.reply(CANCEL, { json: {} });
    stop.abort();
    while (w.runtime.requests(CANCEL).length === 0) await new Promise((done) => setTimeout(done, 5));
    w.runtime.release([{ id: "2-0", data: { type: "error", code: "cancelled" } }]);

    const result = await running;
    assert.equal(result.errorCode, "cancelled");
    assert.equal(result.signal, "SIGTERM");
    assert.equal(w.runtime.requests(CANCEL)[0]?.body?.["thread_id"], threadOf("user-a"));
  });

  test("stopped while looking something up is not tried again", async () => {
    const stop = new AbortController();
    stop.abort();
    const result = await go({ signal: stop.signal });
    assert.equal(result.errorCode, "cancelled");
    assert.equal(result.errorFamily, undefined);
  });

  test("with a log that cannot be written still finishes", async () => {
    w.runtime.reply(QUEUED, { frames: recording("tool-call")[0]!.frames! });
    const context = run();
    context.onLog = () => Promise.reject(new Error("disk full"));
    assert.equal((await execute(context, w.dependencies)).exitCode, 0);
  });

  test("never writes the key or a token to its log", async () => {
    w.runtime.reply(QUEUED, { frames: recording("tool-call")[0]!.frames! });
    const context = run();
    await execute(context, w.dependencies);
    assert.ok(context.logs.length > 0);
    assert.doesNotMatch(context.logs.join(""), /PRIVATE KEY|eyJ|Bearer/);
  });
});
