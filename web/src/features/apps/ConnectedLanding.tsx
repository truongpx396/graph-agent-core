import { cx } from "@/shared/lib/classes";
import { ChooseAccount } from "./ChooseAccount";
import { outcomeText } from "./outcome";
import { useApp } from "./queries";
import { type ConnectOutcome, replace } from "./route";

/** The tab a conversation's connect card opened comes back here: it says whether it worked, and that the conversation is in the other tab. */
export function ConnectedLanding({ outcome, enabled }: { outcome: ConnectOutcome; enabled: boolean }) {
  const appId = outcome && "connected" in outcome ? outcome.connected : null;
  const app = useApp(appId ?? "", enabled && appId !== null);
  if (outcome && "connected" in outcome) {
    return (
      <section id="appsConnected" className="flex flex-1 flex-col items-center justify-center gap-2 p-6 text-center">
        <h2 className="text-base font-semibold">Connected</h2>
        <p className="text-sm text-ink-2">
          {app.data ? `${app.data.name} is connected. ` : ""}You can close this tab and press Continue in the conversation.
        </p>
      </section>
    );
  }
  if (outcome && "choose" in outcome) {
    return (
      <section id="appsConnected" className="flex flex-1 flex-col items-center justify-center gap-2 p-6">
        <ChooseAccount appId={outcome.app} choice={outcome.choose} enabled={enabled} onDone={() => replace(`#/apps/connected?connected=${outcome.app}`)} />
      </section>
    );
  }
  const said = outcomeText(outcome, "The app");
  return (
    <section id="appsConnected" className="flex flex-1 flex-col items-center justify-center gap-2 p-6 text-center">
      <h2 className="text-base font-semibold">Not connected</h2>
      <output className={cx("rounded-lg px-3 py-2 text-sm", said?.failed ? "bg-danger-soft text-ink" : "bg-surface text-ink")}>
        {said?.text ?? "Nothing was connected. Close this tab and try again from the conversation."}
      </output>
    </section>
  );
}
