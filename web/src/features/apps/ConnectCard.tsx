// In a conversation, where a connected-app call could not run because the app is not connected (or must be connected again): the app, a button
// that starts the connect in a new tab (so the conversation stays open here), and Continue, which asks the agent again. The card never resumes a
// turn by itself: Continue is the person's own message (specs/038 FR-046).
import { useState } from "react";
import type { ConnectPrompt } from "@/shared/api";
import { button, cx } from "@/shared/lib/classes";
import { connectApp } from "./api";
import { useApp } from "./queries";
import { appHash, CONNECTED_RETURN } from "./route";

export const continueText = (appName: string) => `I connected ${appName}. Please continue.`;

export function ConnectCard({ prompt, onContinue, enabled = true }: { prompt: ConnectPrompt; onContinue: (text: string) => void; enabled?: boolean }) {
  const app = useApp(prompt.app, enabled);
  const [failed, setFailed] = useState(false);
  const reconnect = prompt.kind === "needs_reconnect";

  async function connect() {
    setFailed(false);
    // A secret is pasted on the app's own page; that page is opened in the new tab rather than asking for it here.
    if (app.data?.secret_label) {
      window.open(`/${appHash(prompt.app)}`, "_blank", "noopener");
      return;
    }
    // Opened now, while the click still counts as the person's: a tab opened after the request returns is blocked as a pop-up.
    const tab = window.open("", "_blank");
    try {
      const started = await connectApp(prompt.app, { scope: "personal", return_to: CONNECTED_RETURN });
      if (tab && "authorize_url" in started) {
        tab.opener = null;
        tab.location.href = started.authorize_url;
      } else tab?.close();
    } catch {
      tab?.close();
      setFailed(true);
    }
  }

  return (
    <div className="connect-card my-2 flex flex-col gap-2 rounded-lg border border-line bg-surface px-3 py-2.5" data-app={prompt.app} data-kind={prompt.kind}>
      <div className="flex items-center gap-2.5">
        {app.data?.logo_url && <img src={app.data.logo_url} alt="" className="size-8 shrink-0 rounded-md bg-elevated p-1" />}
        <div className="min-w-0 flex-1">
          <div className="text-sm font-semibold">{prompt.app_name}</div>
          <div className="text-xs text-ink-2">{prompt.message}</div>
        </div>
      </div>
      <div className="flex flex-wrap gap-1.5">
        <button type="button" className={cx(button, "connect-card-connect font-medium")} onClick={() => void connect()}>
          {reconnect ? "Reconnect" : "Connect"}
        </button>
        <button type="button" className={cx(button, "connect-card-continue")} onClick={() => onContinue(continueText(prompt.app_name))}>
          Continue
        </button>
      </div>
      {failed && <output className="text-xs text-ink-2">That didn't start. Open {prompt.app_name} on the Apps page to connect it.</output>}
    </div>
  );
}
