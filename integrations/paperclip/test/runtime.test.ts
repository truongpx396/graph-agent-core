// The runtime client against the recorded exchanges (tests/contract/recordings), which a test of the runtime keeps true.
import assert from "node:assert/strict";
import { afterEach, beforeEach, describe, test } from "node:test";

import { Runtime, RuntimeRefused, RuntimeUnreachable } from "../src/runtime.js";
import { signToken } from "../src/token.js";
import { FakeRuntime, type Frame, frames, keys, recording } from "./support.js";

const { publicKey, privatePem } = keys();
const { createPrivateKey } = await import("node:crypto");
const key = createPrivateKey(privatePem);

let fake: FakeRuntime;
let runtime: Runtime;
beforeEach(async () => {
  fake = new FakeRuntime(publicKey);
  await fake.start();
  runtime = new Runtime({
    apiUrl: fake.url,
    domain: "support",
    token: () => signToken({ platform: "paperclip", audience: "a", tenant: "north", user: "u", key }),
    retryDelayMs: 5,
  });
});
afterEach(() => fake.stop());

const turn = (resend = true) => runtime.stream("/chat/stream/queued", { thread_id: "thread-1", message: "hi" }, { resend });
const firstFrames = (name: string): Frame[] => recording(name)[0]!.frames!;

describe("a stream", () => {
  test("is read to its end, with the tool calls reported", async () => {
    fake.reply("POST /chat/stream/queued", { frames: firstFrames("tool-call") });
    const lines: string[] = [];
    const outcome = await runtime.stream("/chat/stream/queued", { thread_id: "thread-1" }, { resend: true, onTool: (line) => lines.push(line) });
    assert.equal(outcome.kind, "done");
    assert.ok(outcome.text.length > 0);
    assert.ok(lines.length >= 2);
  });

  test("takes back what a rewrite takes back", async () => {
    fake.reply("POST /chat/stream/queued", {
      frames: frames({ type: "token", content: "wrong" }, { type: "retry" }, { type: "token", content: "right" }, { type: "done" }),
    });
    assert.equal((await turn()).text, "right");
  });

  test("is read on from the last position after a dropped connection", async () => {
    const whole = firstFrames("plain-answer");
    fake.reply("POST /chat/stream/queued", { frames: whole.slice(0, 5), drop: true });
    fake.reply("GET /chat/stream/{id}", { frames: whole.slice(5) });
    const outcome = await turn();
    assert.equal(outcome.text, "There is nothing urgent in the queue today.");
    const [again] = fake.requests("GET /chat/stream/{id}");
    assert.equal(again?.path, "/chat/stream/req-1");
    assert.equal(again?.headers["last-event-id"], whole[4]!.id);
  });

  test("carries the pause", async () => {
    fake.reply("POST /chat/stream/queued", { frames: firstFrames("approval-approved") });
    const outcome = await turn();
    assert.ok(outcome.kind === "waiting");
    assert.equal(outcome.pending.approvalId, "apr_1");
    assert.equal(outcome.pending.toolCalls[0]?.name, "create_ticket");
  });

  test("a refusal keeps its code and is not tried again", async () => {
    fake.reply("POST /chat/stream/queued", { status: 403, json: { code: "domain_not_listed", message: "no" } });
    await assert.rejects(turn(), (error) => error instanceof RuntimeRefused && error.code === "domain_not_listed");
    assert.equal(fake.seen.length, 1);
  });

  test("that cannot be sent again is not, and one that can is", async () => {
    const nowhere = new Runtime({ apiUrl: "http://127.0.0.1:1", domain: "support", token: () => "t", retryDelayMs: 1 });
    await assert.rejects(nowhere.stream("/chat/resume", { thread_id: "t" }, { resend: false }), /not safe to send again/);
    await assert.rejects(nowhere.stream("/chat/stream/queued", { thread_id: "t" }, { resend: true }), RuntimeUnreachable);
  });

  test("that never ends is given up on", async () => {
    const unended = frames({ type: "status", state: "queued" });
    fake.reply("POST /chat/stream/queued", { frames: unended });
    fake.reply("GET /chat/stream/{id}", ...Array.from({ length: 4 }, () => ({ frames: [] })));
    await assert.rejects(turn(), /could not be read to its end/);
  });

  test("does not follow a redirect, which would carry the token elsewhere", async () => {
    fake.reply("POST /chat/stream/queued", { status: 307, json: {}, headers: { Location: `${fake.url}/elsewhere` } });
    await assert.rejects(turn(false), RuntimeUnreachable);
    assert.equal(fake.seen.length, 1);
  });
});

test("a conversation that does not exist yet has nothing waiting", async () => {
  assert.equal(await runtime.pendingApproval("new-thread"), null);
});
