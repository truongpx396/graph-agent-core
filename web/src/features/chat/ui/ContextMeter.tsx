// How much of the context window the open conversation takes (GRAPH_PATTERNS.md pattern 13): a ring, and behind a click the breakdown and what
// the conversation has used. The two are kept apart: one is a size, the other a total that grows with every call.
import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { ApiError, type ContextUsage } from "@/shared/api";
import { chip, cx } from "@/shared/lib/classes";
import { useNow } from "@/shared/lib/useNow";
import { CONTEXT_KEY, readContext } from "../api";
import { useChat } from "../model/store";
import { cacheText, costText, type LastCall, tokensText } from "../model/usage";

const RADIUS = 8;
const AROUND = 2 * Math.PI * RADIUS;

const short = (tokens: number) => (tokens < 1000 ? String(tokens) : `${(tokens / 1000).toFixed(1).replace(/\.0$/, "")}k`);

/** Something used is never shown as 0%. */
function percent(tokens: number, of: number): string {
  const value = (tokens / of) * 100;
  return value > 0 && value < 1 ? "<1%" : `${Math.round(value)}%`;
}

const rows = (usage: ContextUsage): [string, number | null | undefined][] => [
  ["System prompt", usage.system_prompt_tokens],
  ["Tools", usage.tools_tokens],
  ["Messages", usage.message_tokens],
  ["Tool results", usage.tool_result_tokens],
  ["Skills", usage.skill_tokens],
  ["Retrieved context", usage.retrieved_tokens],
  ["Summary of earlier messages", usage.summary_tokens],
  ["Free space", Math.max(usage.window_tokens - usage.used_tokens, 0)],
];

function Ring({ share }: { share: number }) {
  return (
    <svg viewBox="0 0 20 20" className="size-4 -rotate-90" fill="none" strokeWidth="3" aria-hidden="true">
      <circle cx="10" cy="10" r={RADIUS} className="stroke-line-strong" />
      <circle cx="10" cy="10" r={RADIUS} className="stroke-accent" strokeDasharray={`${Math.min(share, 1) * AROUND} ${AROUND}`} />
    </svg>
  );
}

function Used({ total }: { total: ContextUsage["conversation_usage"] }) {
  return (
    <div id="conversationUsage" className="mt-2 border-t border-line pt-2">
      <div className="font-bold text-ink">Used by this conversation</div>
      <div className="font-mono text-muted">
        {total ? `${tokensText(total.tokens)} · ${costText(total.cost_usd ?? null)} · ${total.model_calls} model ${total.model_calls === 1 ? "call" : "calls"}` : "unknown"}
      </div>
      <div className="mt-1 text-muted">Each call sends the context again.</div>
    </div>
  );
}

/** What the latest call read from the provider's prompt cache, and how long ago: beside the ring, because both are about the next call's size and price. */
function CacheHint({ call }: { call: LastCall }) {
  const text = cacheText(call, useNow(5_000));
  if (!text) return null;
  return (
    <span
      id="contextCache"
      className="font-mono text-[0.7rem] whitespace-nowrap text-muted"
      title="How much of the latest model call's input the provider served from its prompt cache, and when that call finished. A cache usually expires after a few minutes without a call; the provider promises no time."
    >
      {text}
    </span>
  );
}

function Breakdown({ usage }: { usage: ContextUsage }) {
  const history = usage.message_tokens + usage.tool_result_tokens + usage.skill_tokens;
  return (
    // `left-auto m-0`: a dialog centres itself by default.
    <dialog open id="contextBreakdown" aria-label="Context" className="absolute right-0 bottom-full left-auto z-10 m-0 mb-2 w-76 rounded-xl border border-line bg-elevated p-3 text-xs text-ink-2 shadow-card">
      <div className="flex items-baseline justify-between gap-2">
        <span className="font-bold text-ink">Context</span>
        <span className="font-mono text-muted">
          {short(usage.used_tokens)} of {short(usage.window_tokens)} tokens
        </span>
      </div>
      <table className="mt-2 w-full">
        <tbody>
          {rows(usage).map(([name, tokens]) => (
            <tr key={name}>
              <th scope="row" className="py-0.5 text-left font-normal">
                {name}
              </th>
              <td className="py-0.5 text-right font-mono text-muted">{typeof tokens === "number" ? short(tokens) : "unknown"}</td>
              <td className="w-12 py-0.5 text-right font-mono text-muted">{typeof tokens === "number" ? percent(tokens, usage.window_tokens) : ""}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <div className="mt-2 border-t border-line pt-2">
        History is {short(history)} of {short(usage.compact_at_tokens)}. Past that, earlier messages are summarized.
      </div>
      <div className="mt-1 text-muted">Estimates: the model counts a little differently.</div>
      <Used total={usage.conversation_usage} />
    </dialog>
  );
}

export function ContextMeter() {
  const threadId = useChat((state) => state.threadId);
  // A new conversation is nothing the server knows of, and one still answering is read when it settles (app/wiring.ts).
  const readable = useChat((state) => state.historyThreadId !== null || (state.entries.length > 0 && state.turn?.phase !== "streaming"));
  const { data, error, refetch } = useQuery({ queryKey: [CONTEXT_KEY, threadId], queryFn: () => readContext(threadId), enabled: readable });
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return undefined;
    const outside = (event: PointerEvent) => {
      if (!box.current?.contains(event.target as Node)) setOpen(false);
    };
    const escape = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false);
    };
    document.addEventListener("pointerdown", outside);
    document.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("pointerdown", outside);
      document.removeEventListener("keydown", escape);
    };
  }, [open]);

  if (!data) {
    // A 404 is a conversation the server never saved (its first message was refused): there is nothing to say.
    if (!error || (error instanceof ApiError && error.status === 404)) return null;
    return (
      <button type="button" className={cx(chip, "ml-auto")} onClick={() => void refetch()}>
        Couldn't load context · Retry
      </button>
    );
  }
  const share = data.used_tokens / data.window_tokens;
  const used = percent(data.used_tokens, data.window_tokens);
  return (
    <div ref={box} className="relative ml-auto flex items-center gap-2">
      {data.last_model_call && <CacheHint call={data.last_model_call} />}
      <button
        type="button"
        id="contextMeter"
        className="flex cursor-pointer items-center gap-1.5 rounded-full border border-line px-2.5 py-1 font-mono text-[0.7rem] text-muted hover:bg-surface-hover focus-visible:outline-2 focus-visible:outline-accent"
        title="Context used"
        aria-label={`Context used: ${used}`}
        aria-expanded={open}
        onClick={() => setOpen((was) => !was)}
      >
        <Ring share={share} />
        {used}
      </button>
      {open && <Breakdown usage={data} />}
    </div>
  );
}
