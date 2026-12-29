import { useEffect, useRef } from "react";
import { AppsPages } from "@/features/apps";
import { AuthBox, useAuth } from "@/features/auth";
import { ApprovalCard, Composer, Outline, pendingApproval, Transcript, useChat, useLiveTurn } from "@/features/chat";
import { ConnectorsPage } from "@/features/connectors";
import { PaymentControlsPage } from "@/features/finance";
import { ConversationTitle, Conversations, NeedsYou, Notices, StoppedNote, useConversationLink, useHistory, useInbox } from "@/features/sessions";
import { ThemeToggle } from "@/features/theme";
import { UploadDialog } from "@/features/uploads";
import { DomainSelect, IdentityPickers, TryAsking, useRuntime, useWorkspace, Welcome } from "@/features/workspace";
import { cx, iconButton } from "@/shared/lib/classes";
import { Icon } from "@/shared/ui/icons";
import { useTurnHints } from "./hints";
import { useDrawerDismiss, useLayout } from "./layout";
import { type Count, SideNav } from "./SideNav";
import { showView, useView, type View } from "./view";

/** A page of cards or tables has room for more than a line of text has. */
const WIDE: ReadonlySet<View> = new Set(["apps", "controls"]);
/** A conversation was chosen on another page: the chat shows it. */
const toChat = () => {
  showView("chat");
  useLayout.getState().closeDrawer();
};

export function App() {
  const ready = useAuth((state) => state.ready);
  const identity = useAuth((state) => state.config.mode === "identity");
  const who = useAuth((state) => state.who);
  const signedOut = useAuth((state) => state.config.mode === "identity" && state.ready && state.who === null);
  const send = useChat((state) => state.send);
  const threadId = useChat((state) => state.threadId);
  const streaming = useChat((state) => state.turn?.phase === "streaming");
  const decide = useChat((state) => state.decide);
  const approval = useChat(pendingApproval);
  // The mail a system run is about, from its start card: said on the approval it pauses for, where the words may carry only its reference.
  const mail = useChat((state) => {
    const opening = state.entries.find((entry) => entry.kind === "system");
    return opening?.kind === "system" ? (opening.start?.mail ?? null) : null;
  });
  // The team's conversation, and this person may read it only: the card is shown without the two answers.
  const canDecide = useChat((state) => state.access?.canApprove !== false);
  const history = useHistory();
  const domain = useWorkspace((state) => state.domain);
  const runtime = useRuntime(ready && !signedOut);
  const agents = runtime.data?.agents ?? [];
  const agent = agents.find((candidate) => candidate.id === domain);
  const names = Object.fromEntries(agents.map((candidate) => [candidate.id, candidate.display_name]));
  // The payment controls are the finance agent's: a deployment that does not show that domain has no such page, as it has no such route (it answers 404).
  const hasFinance = agents.some((candidate) => candidate.id === "finance");
  const ask = (question: string) => void send(question);
  const busy = useChat((state) => state.turn !== null);
  const startFresh = useChat((state) => state.startFresh);
  // A conversation's own address (`#/c/<domain>/<thread>`, what a Slack notice links to) opens it once the person's list and the domains are known.
  useConversationLink(ready && !signedOut, agents.map((candidate) => candidate.id));
  const view = useView();
  const chatting = view === "chat";
  const signedIn = ready && !signedOut;
  // Read here, for every page: the navigation's counts, and a browser notification for a new pause whichever page is showing.
  const inbox = useInbox(signedIn);
  // A turn this page did not start, in the open conversation (a system run, a teammate's), followed as it happens.
  useLiveTurn(signedIn);
  // The server says when one starts or ends, so the page does not have to keep asking (the poll stays behind it, slower).
  useTurnHints(signedIn);
  // What a page's name carries: how many pauses wait for the person, how many notices are new (red when one is critical).
  const counts: Partial<Record<View, Count>> = {
    "needs-you": { n: inbox.waiting.length, className: "needs-you-count bg-accent text-accent-contrast", title: "waiting for your answer" },
    notices: {
      n: inbox.fresh,
      className: cx("notices-count", inbox.freshCritical ? "bg-danger text-accent-contrast" : "bg-surface-hover text-ink-2"),
      title: "new since you last caught up",
    },
  };
  const { folded, conversationsHidden, drawer, toggleConversations, openDrawer, closeDrawer } = useLayout();
  useDrawerDismiss();
  // The drawer takes the focus while it covers the page, and gives it back to the button that opened it.
  const side = useRef<HTMLDivElement>(null);
  const menu = useRef<HTMLButtonElement>(null);
  const wasOpen = useRef(false);
  useEffect(() => {
    if (drawer) side.current?.focus();
    else if (wasOpen.current) menu.current?.focus();
    wasOpen.current = drawer;
  }, [drawer]);
  const calling = inbox.waiting.length + inbox.fresh;
  return (
    <div className="flex h-dvh">
      {drawer && <div className="fixed inset-0 z-20 bg-scrim desk:hidden" aria-hidden="true" onClick={closeDrawer} />}
      {/* Where to go. On a wide window two columns, on every page and on the chat; on a phone one drawer that holds both, in the same order. */}
      <div
        id="side"
        ref={side}
        tabIndex={-1}
        data-folded={folded || undefined}
        className={cx(
          "group/nav relative bg-sidebar outline-none desk:grid desk:h-dvh desk:shrink-0 desk:grid-rows-[1fr_auto]",
          folded ? "desk:grid-cols-[3.5rem_auto]" : "desk:grid-cols-[13rem_auto]",
          "phone:fixed phone:inset-y-0 phone:left-0 phone:z-30 phone:w-[min(20rem,86vw)] phone:flex-col phone:overflow-y-auto phone:shadow-card",
          drawer ? "phone:flex" : "phone:hidden",
        )}
      >
        <div className="contents desk:row-start-1 desk:flex desk:min-h-0 desk:flex-col desk:border-r desk:border-line">
          <SideNav view={view} shown={(page) => page === "chat" || (signedIn && (page !== "controls" || hasFinance))} counts={counts} />
        </div>
        {/* Hidden, not unmounted, on the other pages: the search and what was scrolled to are still there on the way back. A phone's drawer always has it. */}
        <aside
          id="domainSidebar"
          aria-label="Conversations"
          className={cx("flex flex-col pt-3 desk:col-start-2 desk:row-span-2 desk:row-start-1 desk:h-dvh desk:w-72 desk:border-r desk:border-line phone:flex-1", (!chatting || conversationsHidden) && "desk:hidden")}
        >
          <div className="shrink-0 px-3 pb-3">
            <DomainSelect agents={agents} failed={runtime.isError} onRetry={() => void runtime.refetch()} />
          </div>
          <Conversations ready={ready} signedOut={signedOut} names={names} onOpen={toChat} />
        </aside>
        {/* What belongs to the person, or to no conversation at all. */}
        <div className="flex flex-col gap-0.5 phone:grid phone:grid-cols-[1.4fr_1fr] border-t border-line bg-sidebar px-2 py-2 pb-[max(0.5rem,env(safe-area-inset-bottom))] desk:col-start-1 desk:row-start-2 desk:border-r phone:sticky phone:bottom-0">
          {/* Not offered to someone the upload would refuse. */}
          {!signedOut && <UploadDialog />}
          <ThemeToggle />
          {identity ? who && <AuthBox /> : <IdentityPickers />}
        </div>
      </div>
      <main inert={drawer} className="flex h-dvh min-w-0 flex-1 flex-col">
        <header className={cx("flex flex-wrap items-center gap-1.5 px-4 py-2 phone:border-b phone:border-line phone:px-2 phone:py-1", !chatting && !signedOut && "desk:hidden")}>
          <button type="button" id="menuButton" ref={menu} className={cx(iconButton, "relative desk:hidden")} aria-label={calling > 0 ? `Menu, ${calling} for you` : "Menu"} aria-expanded={drawer} onClick={openDrawer}>
            <Icon name="menu" label="" className="size-5" />
            {calling > 0 && <span aria-hidden="true" className={cx("absolute top-2.5 right-2.5 size-2 rounded-full", inbox.freshCritical ? "bg-danger" : "bg-accent")} />}
          </button>
          {chatting && (
            <button
              type="button"
              id="conversationsToggle"
              className={cx(iconButton, "phone:hidden")}
              title={conversationsHidden ? "Show the conversations" : "Hide the conversations"}
              aria-label="Conversations"
              aria-pressed={!conversationsHidden}
              onClick={toggleConversations}
            >
              <Icon name="panel" label="" className="size-4" />
            </button>
          )}
          {chatting ? <ConversationTitle enabled={signedIn} /> : <span className="flex-1 truncate text-sm font-semibold desk:hidden">Graph Agent Core</span>}
          {chatting && <Outline key={threadId} history={history} />}
          {/* Where the list, and its own button, are out of sight. */}
          {chatting && (
            <button type="button" className={cx(iconButton, !conversationsHidden && "desk:hidden")} aria-label="Start a new conversation" title="New conversation" disabled={streaming} onClick={startFresh}>
              <Icon name="plus" label="" className="size-5" />
            </button>
          )}
          {signedOut && <AuthBox />}
        </header>
        <div className={cx("mx-auto flex min-h-0 w-full flex-1 flex-col px-5 pb-3 phone:px-3 phone:pb-[max(0.5rem,env(safe-area-inset-bottom))]", !chatting && "pt-5 phone:pt-3", WIDE.has(view) ? "max-w-5xl" : "max-w-[800px]")}>
          <div hidden={!chatting} className="flex min-h-0 flex-1 flex-col">
            <Transcript history={history} welcome={<Welcome agent={agent} signedOut={signedOut} onAsk={ask} />} />
            {/* Above the composer, where the person is looking; not before the conversation it belongs to is on screen. */}
            {!history.loading && <StoppedNote enabled={signedIn} />}
            {approval && !history.loading && <ApprovalCard approval={approval} canDecide={canDecide} mail={mail} onDecide={(approved) => void decide(approved)} />}
            <Composer
              domainName={agent?.display_name ?? domain}
              automatic={agent?.tools.filter((tool) => tool.auto_approve).map((tool) => tool.label)}
              ideas={!signedOut && <TryAsking key={domain} disabled={busy} onAsk={ask} />}
            />
          </div>
          {signedIn && view === "needs-you" && <NeedsYou inbox={inbox} names={names} onOpen={toChat} />}
          {signedIn && view === "notices" && <Notices inbox={inbox} names={names} onOpen={toChat} />}
          {view === "controls" && hasFinance && <PaymentControlsPage ready={ready} signedOut={signedOut} />}
          {view === "apps" && <AppsPages ready={ready} signedOut={signedOut} />}
          {view === "connectors" && <ConnectorsPage ready={ready} signedOut={signedOut} agents={agents.map((candidate) => ({ id: candidate.id, name: candidate.display_name }))} />}
        </div>
      </main>
    </div>
  );
}
