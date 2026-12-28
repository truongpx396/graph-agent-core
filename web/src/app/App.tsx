import { AppsPages } from "@/features/apps";
import { AuthBox, useAuth } from "@/features/auth";
import { ApprovalCard, Composer, pendingApproval, Transcript, useChat, useLiveTurn } from "@/features/chat";
import { ConnectorsPage } from "@/features/connectors";
import { PaymentControlsPage } from "@/features/finance";
import { NeedsYou, Notices, SessionList, StoppedNote, SystemRuns, useConversationLink, useHistory, useInbox } from "@/features/sessions";
import { ThemeToggle } from "@/features/theme";
import { UploadDialog } from "@/features/uploads";
import { DomainBrief, DomainSelect, IdentityPickers, useRuntime, useWorkspace, Welcome } from "@/features/workspace";
import { cx } from "@/shared/lib/classes";
import { useTurnHints } from "./hints";
import { showView, useView, type View } from "./view";

const PAGES: { view: View; name: string }[] = [
  { view: "chat", name: "Chat" },
  { view: "needs-you", name: "Needs you" },
  { view: "notices", name: "Notices" },
  { view: "controls", name: "Controls" },
  { view: "apps", name: "Apps" },
  { view: "connectors", name: "Connectors" },
];

const badge = "ml-1.5 rounded-full px-1.5 text-[0.65rem] font-bold";
/** A conversation was chosen on another page: the chat shows it. */
const toChat = () => showView("chat");

export function App() {
  const ready = useAuth((state) => state.ready);
  const identity = useAuth((state) => state.config.mode === "identity");
  const signedOut = useAuth((state) => state.config.mode === "identity" && state.ready && state.who === null);
  const send = useChat((state) => state.send);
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
  // A conversation's own address (`#/c/<domain>/<thread>`, what a Slack notice links to) opens it once the person's list and the domains are known.
  useConversationLink(ready && !signedOut, agents.map((candidate) => candidate.id));
  const view = useView();
  const chatting = view === "chat";
  const signedIn = ready && !signedOut;
  // Read here, for every page: the header's counts, and a browser notification for a new pause whichever page is showing.
  const inbox = useInbox(signedIn);
  // A turn this page did not start, in the open conversation (a system run, a teammate's), followed as it happens.
  useLiveTurn(signedIn);
  // The server says when one starts or ends, so the page does not have to keep asking (the poll stays behind it, slower).
  useTurnHints(signedIn);
  // What a page's name carries: how many pauses wait for the person, how many notices are new (red when one is critical).
  const counts: Partial<Record<View, { n: number; className: string; title: string }>> = {
    "needs-you": { n: inbox.waiting.length, className: "needs-you-count bg-accent text-accent-contrast", title: "waiting for your answer" },
    notices: {
      n: inbox.fresh,
      className: cx("notices-count", inbox.freshCritical ? "bg-danger text-accent-contrast" : "bg-surface-hover text-ink-2"),
      title: "new since you last caught up",
    },
  };
  return (
    <div className="flex h-screen flex-row max-[700px]:h-auto max-[700px]:min-h-screen max-[700px]:flex-col">
      {/* Where am I. Two halves that scroll on their own, so neither a long brief nor a long history pushes the other off screen. */}
      {/* Hidden, not unmounted, on the other page: a half-typed message, the scroll position and a turn in flight are all still there on the way back. */}
      <aside id="domainSidebar" hidden={!chatting} className="flex h-screen w-68 shrink-0 flex-col border-r border-line bg-sidebar max-[700px]:h-auto max-[700px]:w-auto max-[700px]:border-r-0 max-[700px]:border-b">
        <div className="flex min-h-0 flex-1 basis-0 flex-col max-[700px]:flex-none">
          {/* Outside the part that scrolls: which domain you are in does not leave the screen. */}
          <div className="shrink-0 px-4 pt-5 pb-3.5">
            <DomainSelect agents={agents} failed={runtime.isError} onRetry={() => void runtime.refetch()} />
          </div>
          <div id="domainScroll" className="relative flex min-h-0 flex-1 flex-col gap-3.5 overflow-y-auto px-4 pb-5 max-[700px]:max-h-[20vh] max-[700px]:flex-none">
            <DomainBrief agent={agent} onAsk={ask} />
          </div>
        </div>
        <SystemRuns ready={ready} signedOut={signedOut} names={names} />
        <SessionList ready={ready} signedOut={signedOut} names={names} className="min-h-0 flex-1 basis-0 border-t border-line max-[700px]:max-h-[20vh] max-[700px]:flex-none" />
        {/* What the agent knows: apart from the conversation, and not offered to someone the upload would refuse. */}
        {!signedOut && (
          <div className="shrink-0 border-t border-line px-4 py-3">
            <UploadDialog />
          </div>
        )}
      </aside>
      <main className="mx-auto flex h-screen w-full max-w-[760px] min-w-0 flex-1 flex-col px-5 py-4 max-[700px]:h-auto max-[700px]:min-h-[60vh]">
        {/* Who am I, top right: a different kind of scope from the two in the sidebar. */}
        <header className="mb-4 flex flex-wrap items-center gap-2 border-b border-line pb-4">
          <h1 className="flex flex-1 items-center gap-2 whitespace-nowrap text-[1.05rem] font-semibold tracking-tight">
            <span className="size-2.5 shrink-0 rounded-full bg-accent ring-3 ring-accent-soft" />
            Graph Agent Core
          </h1>
          {/* The pages: the conversation, what asks for the person in any domain (a pause they may answer, what the team was told), and where critical notices
              go. The fragment is the page (app/view.ts). Only the chat is there for someone signed out. */}
          <nav aria-label="Pages" className="flex flex-wrap items-center gap-1">
            {PAGES.filter((page) => (signedIn || page.view === "chat") && (page.view !== "controls" || hasFinance)).map((page) => {
              const count = counts[page.view];
              return (
                <button
                  key={page.view}
                  type="button"
                  id={`nav-${page.view}`}
                  aria-current={page.view === view ? "page" : undefined}
                  className="flex cursor-pointer items-center rounded-lg px-2.5 py-1 text-sm text-ink-2 hover:bg-surface-hover aria-[current=page]:bg-surface-hover aria-[current=page]:font-semibold aria-[current=page]:text-ink focus-visible:outline-2 focus-visible:outline-accent"
                  onClick={() => showView(page.view)}
                >
                  {page.name}
                  {count && count.n > 0 && (
                    <span className={cx(badge, count.className)} title={`${count.n} ${count.title}`}>
                      {count.n}
                    </span>
                  )}
                </button>
              );
            })}
          </nav>
          {identity ? <AuthBox /> : <IdentityPickers />}
          <ThemeToggle />
        </header>
        <div hidden={!chatting} className="flex min-h-0 flex-1 flex-col">
          <Transcript history={history} welcome={<Welcome agent={agent} onAsk={ask} />} />
          {/* Above the composer, where the person is looking; not before the conversation it belongs to is on screen. */}
          {!history.loading && <StoppedNote enabled={signedIn} />}
          {approval && !history.loading && <ApprovalCard approval={approval} canDecide={canDecide} mail={mail} onDecide={(approved) => void decide(approved)} />}
          <Composer domainName={agent?.display_name ?? domain} automatic={agent?.tools.filter((tool) => tool.auto_approve).map((tool) => tool.label)} />
        </div>
        {signedIn && view === "needs-you" && <NeedsYou inbox={inbox} names={names} onOpen={toChat} />}
        {signedIn && view === "notices" && <Notices inbox={inbox} names={names} onOpen={toChat} />}
        {view === "controls" && hasFinance && <PaymentControlsPage ready={ready} signedOut={signedOut} />}
        {view === "apps" && <AppsPages ready={ready} signedOut={signedOut} />}
        {view === "connectors" && <ConnectorsPage ready={ready} signedOut={signedOut} agents={agents.map((candidate) => ({ id: candidate.id, name: candidate.display_name }))} />}
      </main>
    </div>
  );
}
