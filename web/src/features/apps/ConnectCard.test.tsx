// The connect card a conversation shows where a connected-app call could not run, and the page its tab comes back to (specs/038 US4).
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { ConnectPrompt } from "@/shared/api";
import { fakeApi, json } from "@/test/fakeApi";
import { AppsPages } from "./AppsPages";
import { ConnectCard } from "./ConnectCard";
import { readRoute } from "./route";

afterEach(() => vi.unstubAllGlobals());

const prompt = (over: Partial<ConnectPrompt> = {}): ConnectPrompt => ({
  kind: "not_connected", app: "gmail", app_name: "Gmail", message: "Gmail is not connected for you or your team.", ...over,
});
const app = (over: object = {}) => ({
  id: "gmail", name: "Gmail", category: "communication", description: "Email.", logo_url: "/v1/apps/gmail/logo", configured: true, method: "oauth2",
  scopes_allowed: ["personal", "team"], can_manage_team: false, secret_label: null, secret_help: null, accounts: { yours: [], team: [] }, tools: [], ...over,
});

function wrap(children: ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}>{children}</QueryClientProvider>);
}

function fakeTab() {
  const tab = { location: { href: "" }, opener: {} as unknown, close: vi.fn<() => void>() };
  const open = vi.fn<(url?: string, target?: string, features?: string) => typeof tab | null>(() => tab);
  vi.stubGlobal("open", open);
  return { tab, open };
}

describe("the connect card", () => {
  it("shows the app, why the call stopped, and Connect", async () => {
    fakeApi({ "GET /v1/apps/gmail": () => json(app()) });
    const { container } = wrap(<ConnectCard prompt={prompt()} onContinue={() => undefined} />);

    expect(screen.getByText("Gmail")).toBeTruthy();
    expect(screen.getByText("Gmail is not connected for you or your team.")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Connect" })).toBeTruthy();
    await waitFor(() => expect(container.querySelector("img")?.getAttribute("src")).toBe("/v1/apps/gmail/logo"));
  });

  it("says Reconnect for an account that must be connected again", () => {
    fakeApi({ "GET /v1/apps/gmail": () => json(app()) });
    wrap(<ConnectCard prompt={prompt({ kind: "needs_reconnect" })} onContinue={() => undefined} />);

    expect(screen.getByRole("button", { name: "Reconnect" })).toBeTruthy();
  });

  it("starts the sign-in in a new tab that comes back to the Connected page, and cuts the tab off from this one", async () => {
    const api = fakeApi({
      "GET /v1/apps/gmail": () => json(app()),
      "POST /v1/apps/gmail/connections": () => json({ authorize_url: "https://accounts.google.com/o/oauth2/v2/auth?state=s" }),
    });
    const { tab, open } = fakeTab();
    const { container } = wrap(<ConnectCard prompt={prompt()} onContinue={() => undefined} />);
    await waitFor(() => expect(container.querySelector("img")).not.toBeNull()); // the app has loaded: it says how it connects

    await userEvent.setup().click(screen.getByRole("button", { name: "Connect" }));

    await waitFor(() => expect(tab.location.href).toBe("https://accounts.google.com/o/oauth2/v2/auth?state=s"));
    expect(open).toHaveBeenCalledWith("", "_blank");
    expect(tab.opener).toBeNull();
    expect(api.sent("POST /v1/apps/gmail/connections")[0]?.body).toEqual({ scope: "personal", return_to: "/#/apps/connected" });
  });

  it("opens the app's own page for an app connected by a pasted secret, and sends nothing", async () => {
    const api = fakeApi({ "GET /v1/apps/telegram": () => json(app({ id: "telegram", name: "Telegram", method: "secret", secret_label: "Bot token" })) });
    const { open } = fakeTab();
    const { container } = wrap(<ConnectCard prompt={prompt({ app: "telegram", app_name: "Telegram" })} onContinue={() => undefined} />);
    await waitFor(() => expect(container.querySelector("img")).not.toBeNull());

    await userEvent.setup().click(screen.getByRole("button", { name: "Connect" }));

    expect(open).toHaveBeenCalledWith("/#/apps/telegram", "_blank", "noopener");
    expect(api.sent("POST /v1/apps/telegram/connections")).toHaveLength(0);
  });

  it("closes the tab and says where else to connect when the start is refused", async () => {
    fakeApi({ "GET /v1/apps/gmail": () => json(app()), "POST /v1/apps/gmail/connections": () => json({ detail: "not set up" }, 409) });
    const { tab } = fakeTab();
    const { container } = wrap(<ConnectCard prompt={prompt()} onContinue={() => undefined} />);
    await waitFor(() => expect(container.querySelector("img")).not.toBeNull()); // the app has loaded: it says how it connects

    await userEvent.setup().click(screen.getByRole("button", { name: "Connect" }));

    expect(await screen.findByText("That didn't start. Open Gmail on the Apps page to connect it.")).toBeTruthy();
    expect(tab.close).toHaveBeenCalled();
  });

  it("asks the agent again only when Continue is pressed", async () => {
    fakeApi({ "GET /v1/apps/gmail": () => json(app()) });
    const onContinue = vi.fn<(text: string) => void>();
    wrap(<ConnectCard prompt={prompt()} onContinue={onContinue} />);
    expect(onContinue).not.toHaveBeenCalled();

    await userEvent.setup().click(screen.getByRole("button", { name: "Continue" }));

    expect(onContinue).toHaveBeenCalledExactlyOnceWith("I connected Gmail. Please continue.");
  });
});

describe("the page a connect's tab comes back to", () => {
  it("is its own route, before an app's", () => {
    expect(readRoute("#/apps/connected?connected=gmail")).toEqual({ page: "connected", outcome: { connected: "gmail" } });
    expect(readRoute("#/apps/connected?connect_error=denied")).toEqual({ page: "connected", outcome: { error: "denied" } });
  });

  it("says it worked and to go back to the conversation", async () => {
    window.history.replaceState(null, "", "/#/apps/connected?connected=gmail");
    fakeApi({ "GET /v1/apps/gmail": () => json(app()) });
    wrap(<AppsPages ready signedOut={false} />);

    expect(await screen.findByText("Gmail is connected. You can close this tab and press Continue in the conversation.")).toBeTruthy();
  });

  it("says why nothing was connected", () => {
    window.history.replaceState(null, "", "/#/apps/connected?connect_error=denied");
    fakeApi({});
    wrap(<AppsPages ready signedOut={false} />);

    expect(screen.getByText("Not connected")).toBeTruthy();
    expect(screen.getByText("You didn't allow access in The app, so nothing was connected.")).toBeTruthy();
  });
});
