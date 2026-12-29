import { type DragEvent, type FormEvent, type KeyboardEvent, type ReactNode, useCallback, useEffect, useRef, useState } from "react";
import { control, cx, iconButton, popover } from "@/shared/lib/classes";
import { useDismiss } from "@/shared/lib/useDismiss";
import { Icon } from "@/shared/ui/icons";
import { COMPACT_COMMAND, pendingApproval, someoneElses, useChat } from "../model/store";
import { ContextMeter } from "./ContextMeter";
import { Steps } from "./Steps";
import { useAttachment } from "./useAttachment";

const round = "inline-flex size-9 phone:size-11 shrink-0 cursor-pointer items-center justify-center rounded-full disabled:cursor-default disabled:opacity-50";
const NOTHING: string[] = [];

/** An image for the message: a file, or an address. Behind one button, since most messages carry neither. */
function AttachImage({ image }: { image: ReturnType<typeof useAttachment> }) {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const close = useCallback(() => setOpen(false), []);
  useDismiss(open, close, box);
  return (
    <div ref={box} className="relative">
      <button type="button" id="attachButton" className={cx(iconButton, "rounded-full")} title="Attach an image, or drop one here" aria-label="Attach an image" aria-expanded={open} onClick={() => setOpen(!open)}>
        <Icon name="clip" label="" className="size-4.5" />
      </button>
      {open && (
        <dialog open aria-label="Attach an image" className={cx(popover, "desk:right-auto desk:left-0 desk:w-72")}>
          {/* The input keeps the keyboard's way in; the label is what a pointer presses. */}
          <label htmlFor="imageFile" className="flex cursor-pointer items-center justify-center rounded-lg border border-line-strong px-3 py-2 text-sm font-medium text-ink has-focus-visible:outline-2 has-focus-visible:outline-accent hover:bg-surface-hover phone:min-h-11">
            Choose an image
            <input
              id="imageFile"
              type="file"
              accept="image/*"
              className="sr-only"
              onChange={(event) => {
                image.pickFile(event.target.files?.[0]);
                close();
              }}
            />
          </label>
          <input
            id="imageUrl"
            className={cx(control, "mt-2 w-full")}
            autoComplete="off"
            placeholder="or paste an image address"
            aria-label="Image address"
            value={image.url}
            onChange={(event) => image.typeUrl(event.target.value)}
            onKeyDown={(event) => {
              // Enter would send the message from here.
              if (event.key !== "Enter") return;
              event.preventDefault();
              close();
            }}
          />
          {/* Not verified with this app: GRAPH_PATTERNS.md pattern 44. */}
          <p className="mt-2 text-muted">Not every model can see images.</p>
        </dialog>
      )}
    </div>
  );
}

/**
 * `domainName`: which agent the message goes to, picked in the sidebar. `automatic`: what that agent may do without asking in autonomous
 * mode, in the server's words. Empty here means the mode does not exist and there is no switch. `ideas`: what to ask, composed by the app.
 */
export function Composer({ domainName, automatic = NOTHING, ideas }: { domainName: string; automatic?: string[]; ideas?: ReactNode }) {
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
    // Not on a touch screen: the focus opens the keyboard there, over the answer that has just arrived.
    if (!busy && !window.matchMedia?.("(pointer: coarse)").matches) input.current?.focus();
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
    // The whole form takes a dropped image. The keyboard's way is the attach button.
    // oxlint-disable-next-line jsx-a11y/no-noninteractive-element-interactions
    <form
      id="form"
      className="mt-1 flex flex-wrap gap-2 pt-2"
      onSubmit={submit}
      onDragOver={(event) => {
        event.preventDefault();
        setDragging(true);
      }}
      onDragLeave={() => setDragging(false)}
      onDrop={drop}
    >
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
      {image.attachment && (
        <div id="imagePreview" className="flex basis-full items-center gap-2 rounded-lg bg-surface px-2 py-1.5 text-xs text-ink-2">
          {/* An address is not fetched to be shown: only a file already here has a picture. */}
          {image.file && <img src={image.file.uri} alt="" className="size-8 rounded object-cover" />}
          <span className="flex-1 truncate">{image.attachment.label}</span>
          <button type="button" className="cursor-pointer px-1" title="Remove attached image" aria-label="Remove attached image" onClick={image.clear}>
            ✕
          </button>
        </div>
      )}
      <div className={cx("flex basis-full items-end gap-1 rounded-2xl border border-line-strong bg-elevated p-1.5 shadow-card focus-within:border-accent", dragging && "border-accent bg-accent-soft")}>
        <AttachImage image={image} />
        <textarea
          id="input"
          ref={input}
          rows={1}
          className="field-sizing-content max-h-40 min-w-0 flex-1 resize-none bg-transparent px-1.5 py-1.5 text-[0.95rem] text-ink outline-none placeholder:text-muted phone:py-2.5"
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
      </div>
      <div className="composer-pills flex basis-full flex-wrap items-center gap-1.5">
        {ideas}
        <span id="composerDomain" className="truncate rounded-full border border-line px-2.5 py-1 text-xs text-ink-2 phone:max-w-28" title="Pick another above the conversations">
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
    </form>
  );
}
