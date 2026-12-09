// The hint stream (specs/035, docs/RUNTIME_PATTERNS.md pattern 168): one per tab, telling the page that a turn started or ended in a conversation the person may read.
// A hint is a signal and never what happened: the page asks the API, as itself, for anything else, so a hint that is late, repeated or lost shows nothing wrong. A lost one
// costs a wait for the slow poll that stays behind the stream (`safetyPoll`); that poll is the whole of the page's fallback when the API has hints off.
import { create } from "zustand";
import { apiFetch } from "./http";
import { readEventStream } from "./sse";
import type { HintFrame } from "./types";

export type HintKind = "started" | "settled" | "resync";
export interface Hint {
  kind: HintKind;
  /** Empty for `resync`. */
  threadId: string;
  domain: string;
}

/** `up`: the server said hello and hints arrive. `down`: a stream ended or failed and the next is waited for. `off`: none, because the page is signed out or the API has hints off. */
export type HintLink = "off" | "down" | "up";
export const useHintLink = create<{ link: HintLink }>(() => ({ link: "off" }));
const setLink = (link: HintLink) => useHintLink.setState({ link });
export const useHintsUp = (): boolean => useHintLink((state) => state.link === "up");

/** What a poll that a hint replaces waits while the stream is up: only the safety net for a hint that was lost. Without the stream the poll keeps its own wait. */
export const SAFETY_POLL_MS = 300_000;
export const safetyPoll = (everyMs: number, up: boolean): number => (up ? Math.max(everyMs, SAFETY_POLL_MS) : everyMs);

/** The wait after a stream that ended as it should (`bye age`): jitter alone, because a deploy ends every page's stream at once. */
export const RECONNECT_SPREAD_MS = 2_000;
export const RECONNECT_BASE_MS = 1_000;
export const RECONNECT_CAP_MS = 30_000;
/** A stream that lived this long before it ended is a healthy one: what follows is a fresh start, not one more failure. */
export const HEALTHY_AFTER_MS = 20_000;

/** The wait before the next connection after `failures` in a row: half fixed and half random, doubling to a cap. Zero failures is only the spread. */
export function reconnectDelay(failures: number, random: () => number = Math.random): number {
  if (failures <= 0) return random() * RECONNECT_SPREAD_MS;
  const ceiling = Math.min(RECONNECT_CAP_MS, RECONNECT_BASE_MS * 2 ** failures);
  return ceiling / 2 + (random() * ceiling) / 2;
}

const KINDS: ReadonlySet<string> = new Set(["started", "settled", "resync"]);
const RESYNC: Hint = { kind: "resync", threadId: "", domain: "" };

/** The server's own `Retry-After` (a refusal while it stops, or past the person's cap), in ms; 0 when it sent none. */
function retryAfterMs(response: Response): number {
  const seconds = Number(response.headers.get("Retry-After"));
  return Number.isFinite(seconds) && seconds > 0 ? seconds * 1_000 : 0;
}

function sleep(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    const done = () => {
      clearTimeout(timer);
      signal.removeEventListener("abort", done);
      resolve();
    };
    const timer = setTimeout(done, ms);
    signal.addEventListener("abort", done, { once: true });
  });
}

interface Clock {
  random?: () => number;
  now?: () => number;
}

async function run(signal: AbortSignal, onHint: (hint: Hint) => void, { random = Math.random, now = Date.now }: Clock): Promise<void> {
  const tell = (hint: Hint) => {
    try {
      onHint(hint);
    } catch {
      // A handler's own failure is not the stream's: one bad hint must not end the connection.
    }
  };
  let failures = 0;
  while (!signal.aborted) {
    const began = now();
    let heard = false;
    let reason: string | null = null;
    let asked = 0;
    try {
      const response = await apiFetch("/chat/events", { signal });
      // Not signed in, or this API has hints off (or is older than them): the page polls, and nothing here would change that by asking again.
      if (response.status === 404 || response.status === 401) return setLink("off");
      if (!response.ok) {
        asked = retryAfterMs(response);
        throw new Error(`HTTP ${response.status}`);
      }
      for await (const frame of readEventStream<HintFrame>(response)) {
        if (frame.type === "hello") {
          heard = true;
          setLink("up");
          tell(RESYNC); // what happened before this stream was listening is unknown
        } else if (frame.type === "hint") {
          if (KINDS.has(frame.kind)) tell({ kind: frame.kind as HintKind, threadId: frame.thread_id, domain: frame.domain });
        } else if (frame.type === "bye") {
          reason = frame.reason;
          break;
        }
      }
    } catch {
      // A refusal, a dropped connection or a frame that is not JSON: all of them are "connect again after a wait".
    }
    if (signal.aborted) return;
    setLink("down");
    // `unavailable` (the server's broker is down) and a stream that never said hello or died young are failures; `age` is the server's own schedule.
    failures = heard && (reason === "age" || now() - began >= HEALTHY_AFTER_MS) ? 0 : failures + 1;
    await sleep(Math.max(asked, reconnectDelay(failures, random)), signal);
  }
}

/** Opens the stream and keeps it open until the returned function is called. `onHint` is told `resync` at every hello. */
export function openHintStream(onHint: (hint: Hint) => void, clock: Clock = {}): () => void {
  const stop = new AbortController();
  setLink("down");
  void run(stop.signal, onHint, clock);
  return () => {
    stop.abort();
    setLink("off");
  };
}
