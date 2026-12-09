// The hint stream's reader (specs/035): what it tells the page, when it connects again, and what it never does (hammer a server that refuses, outlive a sign-out).
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fakeApi, json, openStream, sse } from "@/test/fakeApi";
import { type Hint, HEALTHY_AFTER_MS, openHintStream, reconnectDelay, RECONNECT_CAP_MS, RECONNECT_SPREAD_MS, safetyPoll, useHintLink } from "./hints";

const hello = { type: "hello", max_age_seconds: 600, keepalive_seconds: 20 };
const hint = (kind: string, thread_id = "t-1") => ({ type: "hint", kind, thread_id, domain: "ops" });
const bye = (reason: string) => ({ type: "bye", reason });
const RESYNC: Hint = { kind: "resync", threadId: "", domain: "" };

/** The n-th request gets the n-th response (the last one after that): a response is read once, so each is a function. */
function script(...responses: (() => Response)[]) {
  let n = 0;
  return () => (responses[Math.min(n++, responses.length - 1)] ?? (() => json({}, 500)))();
}
const wait = (ms: number) => vi.advanceTimersByTimeAsync(ms);
const asked = (api: ReturnType<typeof fakeApi>) => api.sent("GET /chat/events").length;
const link = () => useHintLink.getState().link;
/** `random: () => 1` makes each wait its longest, so a test can name the exact moment. */
function open(onHint?: (hint: Hint) => void) {
  const heard: Hint[] = [];
  const stop = openHintStream(onHint ?? ((next) => void heard.push(next)), { random: () => 1 });
  return { heard, stop };
}

beforeEach(() => vi.useFakeTimers());
afterEach(() => void vi.useRealTimers());

describe("what the stream tells the page", () => {
  it("is up at hello, which asks the page to refetch everything, then passes each hint on", async () => {
    const stream = openStream();
    fakeApi({ "GET /chat/events": () => stream.response });
    const { heard, stop } = open();
    await wait(0);
    expect(link()).toBe("down"); // connecting is not up: the polls keep their own wait until the server has said hello

    stream.send(hello);
    await wait(0);
    expect(link()).toBe("up");
    expect(heard).toEqual([RESYNC]);

    stream.send(hint("started"), hint("mystery"), hint("settled", "t-2"));
    await wait(0);
    expect(heard.slice(1)).toEqual([
      { kind: "started", threadId: "t-1", domain: "ops" },
      { kind: "settled", threadId: "t-2", domain: "ops" },
    ]); // a kind it does not know is ignored, as the contract says
    stop();
  });

  it("goes on after a handler that fails", async () => {
    const stream = openStream();
    fakeApi({ "GET /chat/events": () => stream.response });
    const seen: string[] = [];
    const stop = openHintStream((next) => {
      seen.push(next.kind);
      if (next.kind === "started") throw new Error("a handler's own bug");
    });
    await wait(0);
    stream.send(hello, hint("started"), hint("settled"));
    await wait(0);
    expect(seen).toEqual(["resync", "started", "settled"]);
    stop();
  });
});

describe("connecting again", () => {
  it("after the server's own end (bye age), within the spread, and asks the page to refetch at the next hello", async () => {
    const api = fakeApi({ "GET /chat/events": script(() => sse(hello, hint("started"), bye("age")), () => sse(hello)) });
    const { heard } = open();
    await wait(0);
    expect(asked(api)).toBe(1);
    expect(link()).toBe("down");

    await wait(RECONNECT_SPREAD_MS - 1);
    expect(asked(api)).toBe(1);
    await wait(1);
    expect(asked(api)).toBe(2);
    expect(heard.map((next) => next.kind)).toEqual(["resync", "started", "resync"]);
  });

  it("waits twice as long after each failure, up to a cap", async () => {
    const api = fakeApi({ "GET /chat/events": script(() => json({}, 503), () => json({}, 503), () => json({}, 503), () => sse(hello)) });
    open();
    await wait(0);
    for (const gap of [2_000, 4_000, 8_000]) {
      const before = asked(api);
      await wait(gap - 1);
      expect(asked(api)).toBe(before); // not before its time
      await wait(1);
      expect(asked(api)).toBe(before + 1);
    }
    expect([0, 1, 2, 3, 10].map((failures) => reconnectDelay(failures, () => 1))).toEqual([RECONNECT_SPREAD_MS, 2_000, 4_000, 8_000, RECONNECT_CAP_MS]);
  });

  it("never reconnects at once: a failure always waits at least half of its ceiling", () => {
    expect([1, 2, 3, 10].map((failures) => reconnectDelay(failures, () => 0))).toEqual([1_000, 2_000, 4_000, RECONNECT_CAP_MS / 2]);
  });

  it("waits what the server asked for when that is longer (a refusal while it stops, or over the cap)", async () => {
    const api = fakeApi({ "GET /chat/events": script(() => new Response("", { status: 503, headers: { "Retry-After": "30" } }), () => sse(hello)) });
    open();
    await wait(0);
    await wait(29_999);
    expect(asked(api)).toBe(1);
    await wait(1);
    expect(asked(api)).toBe(2);
  });

  it("counts a stream that never said hello, or ended at once without a bye, as a failure", async () => {
    const api = fakeApi({ "GET /chat/events": script(() => sse(bye("unavailable")), () => sse(), () => sse(hello)) });
    open();
    await wait(0);
    await wait(2_000);
    expect(asked(api)).toBe(2);
    await wait(4_000 - 1); // the second failure waits for twice as long
    expect(asked(api)).toBe(2);
    await wait(1);
    expect(asked(api)).toBe(3);
  });

  it("starts again from the short wait after a stream that lived a good while, even if it ended without a bye", async () => {
    const long = openStream();
    const api = fakeApi({ "GET /chat/events": script(() => json({}, 503), () => long.response, () => sse(hello)) });
    open();
    await wait(0);
    await wait(2_000); // the failure's wait; the stream then says hello and stays open
    long.send(hello);
    await wait(HEALTHY_AFTER_MS + 5_000);
    long.close(); // a proxy or a load balancer cut it
    await wait(RECONNECT_SPREAD_MS - 1);
    expect(asked(api)).toBe(2);
    await wait(1);
    expect(asked(api)).toBe(3); // not after 4 s, as a second failure in a row would be
  });
});

describe("when it does not connect again", () => {
  it("leaves the page to its polls when the API has hints off", async () => {
    const api = fakeApi({}); // no such route: 404
    open();
    await wait(0);
    expect(link()).toBe("off");
    await wait(3_600_000);
    expect(asked(api)).toBe(1);
  });

  it("stops when the person is signed out (a 401)", async () => {
    const api = fakeApi({ "GET /chat/events": () => json({ code: "unauthorized" }, 401) });
    open();
    await wait(0);
    expect(link()).toBe("off");
    await wait(3_600_000);
    expect(asked(api)).toBe(1);
  });

  it("stops asking once the page stops it, whether it is connected or waiting", async () => {
    const stream = openStream();
    const api = fakeApi({ "GET /chat/events": script(() => stream.response, () => json({}, 503)) });
    const { stop } = open();
    await wait(0);
    stream.send(hello);
    await wait(0);
    expect(link()).toBe("up");

    stop();
    expect(link()).toBe("off");
    stream.close();
    await wait(3_600_000);
    expect(asked(api)).toBe(1);

    const waiting = fakeApi({ "GET /chat/events": () => json({}, 503) });
    const second = open();
    await wait(0);
    second.stop();
    await wait(3_600_000);
    expect(asked(waiting)).toBe(1);
  });
});

describe("the poll a hint replaces", () => {
  it("is slowed to a safety net while the stream is up, and never made faster than it was", () => {
    expect([safetyPoll(5_000, true), safetyPoll(60_000, true), safetyPoll(400_000, true)]).toEqual([300_000, 300_000, 400_000]);
    expect([safetyPoll(5_000, false), safetyPoll(60_000, false)]).toEqual([5_000, 60_000]);
  });
});
