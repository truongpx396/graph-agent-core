import { useEffect, useRef } from "react";
import { AppsPages } from "@/features/apps";
import { AuthBox, useAuth } from "@/features/auth";
import { ApprovalCard, Composer, Outline, pendingApproval, Transcript, useChat, useLiveTurn } from "@/features/chat";
import { ConnectorsPage } from "@/features/connectors";
import { PaymentControlsPage } from "@/features/finance";
import { knowledgeAddress, KnowledgePages, useKnowledge } from "@/features/knowledge";
import { ConversationTitle, Conversations, NeedsYou, NoRunOpen, NoticesBell, StoppedNote, SystemRuns, useConversationLink, useHasRuns, useHistory, useInbox, useOwnConversation } from "@/features/sessions";
import { ThemeToggle } from "@/features/theme";
import { UploadDialog } from "@/features/uploads";
import { AgentInfo, DomainSelect, IdentityPickers, useRuntime, useWorkspace, Welcome } from "@/features/workspace";
import { cx, iconButton } from "@/shared/lib/classes";
import { Icon } from "@/shared/ui/icons";
import { useTurnHints } from "./hints";
import { useDrawerDismiss, useLayout, useWideWindow } from "./layout";
import { type Count, SideNav } from "./SideNav";
import { PAGE_TITLE, showView, useView, type View } from "./view";

/** A page of cards or tables has room for more than a line of text has. */
const WIDE: ReadonlySet<View> = new Set(["apps", "controls"]);
/** A conversation was chosen on another page: the chat shows it. */
const toChat = () => {
  showView("chat");
  useLayout.getState().closeDrawer();
};

/** A run was chosen in the list of them. */
const toRuns = () => showView("runs");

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
  const signedIn = ready && !signedOut;
  // Read here, for every page: the navigation's counts, and a browser notification for a new pause whichever page is showing.
  const inbox = useInbox(signedIn);
  // A turn this page did not start, in the open conversation (a system run, a teammate's), followed as it happens.
  useLiveTurn(signedIn);
  // The server says when one starts or ends, so the page does not have to keep asking (the poll stays behind it, slower).
  useTurnHints(signedIn);
  const hasRuns = useHasRuns(signedIn);
  const knowledge = useKnowledge(signedIn);
  const hasTurns = useChat((state) => state.entries.some((entry) => entry.kind === "user"));
  // System runs is laid out as the chat is: the list in the column, what is open beside it. An open run belongs there however it was opened (a notice, Needs you).
  const { runOpen, resume } = useOwnConversation(signedIn);
  const wide = useWideWindow();
  const chatting = view === "chat" && !runOpen;
  const inRuns = view === "runs" || (view === "chat" && runOpen);
  const readingRun = inRuns && runOpen;
  /** A conversation is on screen: the person's, or a run. */
  const talking = chatting || readingRun;
  /** On a phone the list is in the run's place, so the way back to it closes the run. */
  const backToRuns = () => {
    resume();
    showView("runs");
  };
  const pick = (page: View) => {
    if (runOpen && (page === "chat" || (page === "runs" && !wide))) resume();
    showView(page);
    useLayout.getState().closeDrawer();
  };
  const shown = (page: View) => page === "chat" || (signedIn && (page !== "controls" || hasFinance) && (page !== "runs" || hasRuns || view === "runs") && (page !== "knowledge" || knowledge.shown || view === "knowledge"));
  // What a page's name carries: how many pauses wait for the person.
  const counts: Partial<Record<View, Count>> = {
    "needs-you": { n: inbox.waiting.length, className: "needs-you-count bg-accent text-accent-contrast", title: "waiting for your answer" },
    knowledge: { n: knowledge.waiting, className: "knowledge-count bg-accent-soft text-accent", title: "to review" },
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
  const calling = inbox.waiting.length;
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
          <SideNav view={inRuns ? "runs" : view} shown={shown} counts={counts} onPick={pick} />
        </div>
        {/* Hidden, not unmounted, on the other pages: the search and what was scrolled to are still there on the way back. A phone's drawer always has it. */}
        <aside
          id="domainSidebar"
          aria-label={inRuns && wide ? "Runs" : "Conversations"}
          className={cx("flex flex-col pt-3 desk:col-start-2 desk:row-span-2 desk:row-start-1 desk:h-dvh desk:w-72 desk:border-r desk:border-line phone:flex-1", ((!chatting && !inRuns) || (talking && conversationsHidden)) && "desk:hidden")}
        >
          {inRuns && wide && signedIn && <SystemRuns names={names} onOpen={toRuns} />}
          <div hidden={inRuns && wide} className="contents">
            <div className="shrink-0 px-3 pb-3">
              <DomainSelect
                agents={agents}
                failed={runtime.isError}
                onRetry={() => void runtime.refetch()}
                about={
                  !signedOut && (
                    <AgentInfo
                      key={domain}
                      at="picker"
                      agent={agent}
                      disabled={busy}
                      onAsk={(question) => {
                        toChat();
                        ask(question);
                      }}
                    />
                  )
                }
              />
            </div>
            <Conversations ready={ready} signedOut={signedOut} names={names} onOpen={toChat} />
          </div>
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
        {/* One bar on every page: where this is, what can be done here, and at its end the news. */}
        <header className="flex min-h-13 shrink-0 flex-wrap items-center gap-1.5 border-b border-line px-4 py-2 phone:px-2 phone:py-1">
          <button type="button" id="menuButton" ref={menu} className={cx(iconButton, "relative desk:hidden")} aria-label={calling > 0 ? `Menu, ${calling} for you` : "Menu"} aria-expanded={drawer} onClick={openDrawer}>
            <Icon name="menu" label="" className="size-5" />
            {calling > 0 && <span aria-hidden="true" className="absolute top-2.5 right-2.5 size-2 rounded-full bg-accent" />}
          </button>
          {talking && (
            <button
              type="button"
              id="conversationsToggle"
              className={cx(iconButton, "phone:hidden")}
              title={conversationsHidden ? "Show the list" : "Hide the list"}
              aria-label={readingRun ? "Runs" : "Conversations"}
              aria-pressed={!conversationsHidden}
              onClick={toggleConversations}
            >
              <Icon name="panel" label="" className="size-4" />
            </button>
          )}
          {talking || view === "chat" ? (
            <ConversationTitle enabled={signedIn} onRuns={backToRuns} />
          ) : (
            <h1 id="pageTitle" className="min-w-0 flex-1 truncate text-base font-semibold tracking-tight">
              {PAGE_TITLE[view]}
            </h1>
          )}
          {/* What people settled here can become a page: an editor's own action, on an open conversation that is not running (docs/RETRIEVAL_AND_MODEL_PATTERNS.md 225). */}
          {talking && knowledge.edits && hasTurns && !busy && !approval && (
            <a id="draftKnowledge" href={knowledgeAddress.drafts(threadId)} className={iconButton} title="Find what people settled here, for the knowledge pages" aria-label="Draft knowledge from this conversation">
              <Icon name="book" label="" className="size-4" />
            </a>
          )}
          {talking && <Outline key={threadId} history={history} />}
          {/* Where the list, and its own button, are out of sight. */}
          {chatting && (
            <button type="button" className={cx(iconButton, !conversationsHidden && "desk:hidden")} aria-label="Start a new conversation" title="New conversation" disabled={streaming} onClick={startFresh}>
              <Icon name="plus" label="" className="size-5" />
            </button>
          )}
          {signedIn && <NoticesBell inbox={inbox} names={names} onOpen={toChat} />}
          {signedOut && <AuthBox />}
        </header>
        <div className={cx("mx-auto flex min-h-0 w-full flex-1 flex-col px-5 pb-3 phone:px-3 phone:pb-[max(0.5rem,env(safe-area-inset-bottom))]", !talking && "pt-4 phone:pt-3", view === "knowledge" ? "desk:p-0" : WIDE.has(view) ? "max-w-5xl" : "max-w-[760px]")}>
          <div hidden={!talking} className="flex min-h-0 flex-1 flex-col">
            <Transcript history={history} welcome={<Welcome agent={agent} signedOut={signedOut} onAsk={ask} />} />
            {/* Above the composer, where the person is looking; not before the conversation it belongs to is on screen. */}
            {!history.loading && <StoppedNote enabled={signedIn} />}
            {approval && !history.loading && <ApprovalCard approval={approval} canDecide={canDecide} mail={mail} onDecide={(approved) => void decide(approved)} />}
            <Composer
              domainName={agent?.display_name ?? domain}
              automatic={agent?.tools.filter((tool) => tool.auto_approve).map((tool) => tool.label)}
              prompt={readingRun ? "Reply to this run" : undefined}
              ideas={!signedOut && !readingRun && <AgentInfo key={domain} at="composer" agent={agent} disabled={busy} onAsk={ask} />}
            />
          </div>
          {signedIn && view === "needs-you" && <NeedsYou inbox={inbox} names={names} onOpen={toChat} />}
          {signedIn && inRuns && !runOpen && (wide ? <NoRunOpen /> : <SystemRuns names={names} onOpen={toRuns} />)}
          {view === "controls" && hasFinance && <PaymentControlsPage ready={ready} signedOut={signedOut} />}
          {view === "apps" && <AppsPages ready={ready} signedOut={signedOut} />}
          {signedIn && view === "knowledge" && <KnowledgePages names={names} />}
          {view === "connectors" && <ConnectorsPage ready={ready} signedOut={signedOut} agents={agents.map((candidate) => ({ id: candidate.id, name: candidate.display_name }))} />}
        </div>
      </main>
    </div>
  );
}
