import { type DragEvent, type FormEvent, type KeyboardEvent, useEffect, useRef, useState } from "react";
import { control, cx } from "@/shared/lib/classes";
import { COMPACT_COMMAND, pendingApproval, someoneElses, useChat } from "../model/store";
import { ContextMeter } from "./ContextMeter";
import { Steps } from "./Steps";
import { useAttachment } from "./useAttachment";

const round = "inline-flex size-10 shrink-0 cursor-pointer items-center justify-center rounded-full disabled:cursor-default disabled:opacity-50";
const NOTHING: string[] = [];
/**
 * `domainName`: which agent the message goes to, picked in the sidebar. `automatic`: what that agent may do without asking in autonomous
 * mode, in the server's words. Empty here means the mode does not exist and there is no switch.
 */
export function Composer({ domainName, automatic = NOTHING }: { domainName: string; automatic?: string[] }) {
  const busy = useChat((state) => state.turn !== null);
  const streaming = useChat((state) => state.turn?.phase === "streaming");
  const asking = useChat((state) => pendingApproval(state) !== null);
  // Somebody else's account: this person cannot answer it, but an approver can still stop it to go on.
  const owner = useChat((state) => someoneElses(pendingApproval(state)));
  const reconnecting = useChat((state) => state.reconnecting);
  const send = useChat((state) => state.send);
  const autonomous = useChat((state) => state.autonomous);
  const setAutonomous = useChat((state) => state.setAutonomous);
  const stop = useChat((state) => state.stop);
  const access = useChat((state) => state.access);
  const [text, setText] = useState("");
  const [dragging, setDragging] = useState(false);
  const image = useAttachment();
  const input = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    if (!busy) input.current?.focus();
  }, [busy]);

  const submit = (event?: FormEvent) => {
    event?.preventDefault();
    const message = text.trim();
    if (!message || busy) return;
    void send(message, image.attachment);
    setText("");
    image.clear();
  };
  const onKeyDown = (event: KeyboardEvent) => {
    // An input method composing a character uses Enter to accept it.
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      submit(event);
    } else if (event.key === "Escape" && streaming) {
      // Only a running turn: at a pause, stopping would cancel the request the person is looking at.
      event.preventDefault();
      void stop();
    }
  };
  const drop = (event: DragEvent) => {
    event.preventDefault();
    setDragging(false);
    image.pickFile(event.dataTransfer.files[0]);
  };

  // The team's conversation, and this person may only read it. The server refuses a message all the same: this is the words, not the lock.
  if (access && !access.canSend) {
    return (
      <div className="mt-1 flex items-center gap-2 border-t border-line pt-3.5">
        <output id="readOnly" className="block flex-1 text-sm text-ink-2">
          You can read this conversation. {asking ? "A request in it is waiting for an approver." : "Only the team's approvers can continue it."}
        </output>
        {/* A reader follows a run's playbook too: that is most of what there is to read. */}
        <Steps />
      </div>
    );
  }
  // Answering, and stopping what is waiting for an answer, are an approver's: a person who may only write is not told to answer a card they cannot see.
  const mayAnswer = access?.canApprove !== false;

  return (
    <form id="form" className="mt-1 flex flex-wrap gap-2 border-t border-line pt-3.5" onSubmit={submit}>
      {reconnecting && (
        <output id="reconnecting" className="block basis-full rounded-lg bg-surface px-3 py-1.5 text-xs text-ink-2">
          Reconnecting… picks up where it left off
        </output>
      )}
      {asking && mayAnswer && owner !== null && (
        <div className="basis-full text-xs text-muted">The request above is waiting for the owner of {owner}. Stop it to send another message.</div>
      )}
      {asking && mayAnswer && owner === null && <div className="basis-full text-xs text-muted">Answer the request above to send another message.</div>}
      {asking && !mayAnswer && <div className="basis-full text-xs text-muted">A request in this conversation is waiting for an approver.</div>}
      {text.startsWith("/") && (
        <div id="commandHint" className="basis-full text-xs text-muted">
          {COMPACT_COMMAND} summarizes the earlier messages and keeps the latest exchange.
        </div>
      )}
      {/* Above the input, where the person looks before sending. */}
      {image.file && (
        <div id="imagePreview" className="flex basis-full items-center gap-2 rounded-lg bg-surface px-2 py-1.5 text-xs text-ink-2">
          <img src={image.file.uri} alt="" className="size-8 rounded object-cover" />
          <span className="flex-1 truncate">{image.file.label}</span>
          <button type="button" className="cursor-pointer px-1" title="Remove attached image" aria-label="Remove attached image" onClick={image.removeFile}>
            ✕
          </button>
        </div>
      )}
      <textarea
        id="input"
        ref={input}
        rows={1}
        className={cx(control, "field-sizing-content max-h-40 min-w-0 flex-1 resize-none rounded-xl py-2.5 text-[0.95rem]")}
        autoComplete="off"
        placeholder="Ask a question"
        aria-label="Message"
        title={`Enter sends · Shift+Enter starts a new line · Esc stops · ${COMPACT_COMMAND} summarizes earlier messages`}
        value={text}
        onChange={(event) => setText(event.target.value)}
        onKeyDown={onKeyDown}
      />
      {/* One place for both. Send stays in the page while a turn runs, since the browser tests read whether it is enabled. */}
      <button type="submit" id="send" className={cx(round, "bg-linear-135 from-accent to-accent-2 text-accent-contrast shadow-card enabled:hover:brightness-110")} disabled={busy} hidden={busy} title="Send">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" className="size-4">
          <line x1="22" y1="2" x2="11" y2="13" />
          <polygon points="22 2 15 22 11 13 2 9 22 2" />
        </svg>
        <span className="sr-only">Send</span>
      </button>
      {busy && mayAnswer && (
        <button type="button" id="stop" className={cx(round, "border border-line-strong bg-elevated text-ink hover:bg-surface-hover")} title="Stop" onClick={() => void stop()}>
          <svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true" className="size-3.5">
            <rect x="5" y="5" width="14" height="14" rx="2" />
          </svg>
          <span className="sr-only">Stop</span>
        </button>
      )}
      <div className="composer-pills flex basis-full flex-wrap items-center gap-1.5">
        <span id="composerDomain" className="rounded-full border border-line px-2.5 py-1 text-xs text-ink-2" title="Pick another in the sidebar">
          {domainName}
        </span>
        {automatic.length > 0 && (
          <label className="flex cursor-pointer items-center gap-1.5 rounded-full border border-line px-2.5 py-1 text-xs text-ink-2">
            <input id="autonomous" type="checkbox" checked={autonomous} onChange={(event) => setAutonomous(event.target.checked)} />
            Autonomous
          </label>
        )}
        {automatic.length > 0 && autonomous && (
          <span id="autonomousHint" className="text-xs text-ink-2">
            Runs without asking: {automatic.join(", ")}. Anything that reaches outside still asks.
          </span>
        )}
        {/* The playbook's steps beside the context ring: both say where the conversation stands, not what it said. */}
        <div className="ml-auto flex items-center gap-2">
          <Steps />
          <ContextMeter />
        </div>
      </div>
      <div className="flex basis-full items-center gap-2">
        <input
          id="imageUrl"
          className={cx(control, "min-w-0 flex-1")}
          autoComplete="off"
          placeholder="Image address (optional)"
          aria-label="Image address"
          value={image.url}
          onChange={(event) => image.typeUrl(event.target.value)}
        />
        {/* A label for the file input that also accepts a drop: the keyboard path is the input itself. */}
        {/* oxlint-disable-next-line jsx-a11y/no-noninteractive-element-interactions */}
        <label
          id="dropZone"
          htmlFor="imageFile"
          className={cx(
            "cursor-pointer whitespace-nowrap rounded-lg border border-dashed border-line-strong px-3 py-1.5 text-xs text-muted hover:bg-surface",
            dragging && "border-accent bg-accent-soft text-accent",
          )}
          onDragOver={(event) => {
            event.preventDefault();
            setDragging(true);
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={drop}
        >
          📎 Attach an image
        </label>
        <input
          id="imageFile"
          type="file"
          accept="image/*"
          hidden
          onChange={(event) => {
            image.pickFile(event.target.files?.[0]);
            // So picking the same file again after removing it still fires.
            event.target.value = "";
          }}
        />
      </div>
      {/* Said only when it matters. Not verified with this app: GRAPH_PATTERNS.md pattern 44. */}
      {(image.file || image.url) && <div className="basis-full text-[0.72rem] text-muted">Not every model can see images.</div>}
    </form>
  );
}
