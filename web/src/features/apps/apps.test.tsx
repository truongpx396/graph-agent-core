// The Apps pages, as a person uses them, against a fake API (specs/038 US1).
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fakeApi, json } from "@/test/fakeApi";
import { AppsPages } from "./AppsPages";
import { outcomeText } from "./outcome";
import { readRoute } from "./route";

beforeEach(() => window.history.replaceState(null, "", "/#/apps"));
afterEach(() => vi.unstubAllGlobals());

const summary = (overrides: object = {}) => ({
  id: "gmail",
  name: "Gmail",
  category: "communication",
  logo_url: "/v1/apps/gmail/logo",
  tool_count: 6,
  configured: true,
  active_connections: 1,
  scopes_allowed: ["personal", "team"],
  ...overrides,
});
const catalog = (apps: object[] = [summary(), summary({ id: "notion", name: "Notion", category: "productivity", tool_count: 5, active_connections: 0, configured: false })]) => ({
  counts: { all: 2, connected: 1, shared: 0 },
  categories: [
    { id: "communication", name: "Communication", count: 1 },
    { id: "productivity", name: "Productivity", count: 1 },
  ],
  apps,
});
const LONG = "Gmail is Google's email service. ".repeat(8);
const detail = (overrides: object = {}) => ({
  id: "gmail",
  secret_label: null,
  secret_help: null,
  name: "Gmail",
  category: "communication",
  description: LONG,
  logo_url: "/v1/apps/gmail/logo",
  configured: true,
  method: "oauth2",
  scopes_allowed: ["personal", "team"],
  can_manage_team: false,
  accounts: {
    yours: [{ id: "c1", name: "Work", account: "lan@example.com", label: "Work", status: "active", in_use: true, connected_at: "2026-12-23T08:00:00Z", last_used_at: null, missing_scopes: [], blocked_tools: [] }],
    team: [],
  },
  tools: [
    { tool_id: "GMAIL_SEARCH_MESSAGES", title: "Search emails", description: "Find emails with Gmail's search words.", tier: "read_only", asks_first: false, arguments: [{ name: "query", type: "string", required: true, description: "Gmail search syntax." }] },
    { tool_id: "GMAIL_CREATE_DRAFT", title: "Create a draft", description: "Write a draft without sending it.", tier: "mutating", asks_first: true, arguments: [] },
    { tool_id: "GMAIL_SEND_EMAIL", title: "Send an email", description: "Send an email as you.", tier: "outward", asks_first: true, arguments: [] },
  ],
  ...overrides,
});

function show(routes: Parameters<typeof fakeApi>[0], props: { signedOut?: boolean } = {}) {
  const api = fakeApi(routes);
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const view = render(
    <QueryClientProvider client={queryClient}>
      <AppsPages ready signedOut={props.signedOut ?? false} />
    </QueryClientProvider>,
  );
  return { api, user: userEvent.setup(), view };
}

describe("the Apps page", () => {
  it("shows the tabs with their counts and a card per app with its tools, active accounts and set-up state", async () => {
    const { view } = show({ "GET /v1/apps": () => json(catalog()) });

    expect(await screen.findByText("Gmail")).toBeTruthy();
    const tabs = screen.getAllByRole("tab").map((tab) => tab.textContent);
    expect(tabs).toEqual(["All2", "Connected1", "Shared0"]);
    const [gmail, notion] = [...view.container.querySelectorAll(".app-card")];
    expect(gmail?.textContent).toContain("6 tools");
    expect(gmail?.querySelector(".app-active")?.textContent).toBe("1 Active");
    expect(gmail?.querySelector(".app-not-set-up")).toBeNull();
    expect(notion?.querySelector(".app-active")).toBeNull();
    expect(notion?.querySelector(".app-not-set-up")?.textContent).toBe("Not set up");
  });

  it("keeps the search in the address and asks the server with it", async () => {
    const { api, user } = show({ "GET /v1/apps": () => json(catalog()) });
    await screen.findByText("Gmail");

    await user.type(screen.getByRole("searchbox", { name: "Search apps" }), "gm");

    await waitFor(() => expect(window.location.hash).toBe("#/apps?q=gm"));
    await waitFor(() => expect(api.calls.some((call) => call.url === "/v1/apps?q=gm")).toBe(true));
  });

  it("lets the back button change the search: the box follows the address, and never writes its old words back", async () => {
    const { user } = show({ "GET /v1/apps": () => json(catalog()) });
    await screen.findByText("Gmail");
    const box = screen.getByRole<HTMLInputElement>("searchbox", { name: "Search apps" });
    await user.type(box, "gm");
    await waitFor(() => expect(window.location.hash).toBe("#/apps?q=gm"));

    await act(async () => {
      window.history.replaceState(null, "", "/#/apps");
      window.dispatchEvent(new HashChangeEvent("hashchange"));
    });
    await new Promise((resolve) => setTimeout(resolve, 400));

    expect(box.value).toBe("");
    expect(window.location.hash).toBe("#/apps");
  });

  it("filters by tab and by category, each its own step in the history", async () => {
    const { api, user } = show({ "GET /v1/apps": () => json(catalog()) });
    await screen.findByText("Gmail");

    await user.click(screen.getByRole("tab", { name: /Connected/ }));
    await waitFor(() => expect(window.location.hash).toBe("#/apps?tab=connected"));
    await user.click(screen.getByRole("button", { name: /Productivity/ }));

    await waitFor(() => expect(window.location.hash).toBe("#/apps?category=productivity&tab=connected"));
    await waitFor(() => expect(api.calls.at(-1)?.url).toBe("/v1/apps?category=productivity&tab=connected"));
    expect(screen.getByRole("button", { name: /Productivity/ }).getAttribute("aria-pressed")).toBe("true");
  });

  it("says what an empty catalog means, and what an empty search means", async () => {
    const empty = { counts: { all: 0, connected: 0, shared: 0 }, categories: [], apps: [] };
    const { view } = show({ "GET /v1/apps": () => json(empty) });
    await waitFor(() => expect(view.container.querySelector(".apps-empty")?.textContent).toContain("No apps are offered here yet"));

    await act(async () => {
      window.history.replaceState(null, "", "/#/apps?q=zzz");
      window.dispatchEvent(new HashChangeEvent("hashchange"));
    });
    await waitFor(() => expect(view.container.querySelector(".apps-empty")?.textContent).toContain("No app matches"));
  });

  it("offers a retry when the catalog cannot be read, and asks nothing when signed out", async () => {
    const failed = show({ "GET /v1/apps": () => json({ detail: "boom" }, 500) });
    expect(await screen.findByText(/Couldn't load the apps/)).toBeTruthy();
    failed.view.unmount();

    const signedOut = show({ "GET /v1/apps": () => json(catalog()) }, { signedOut: true });
    expect(screen.getByText("Sign in to see the apps you can connect.")).toBeTruthy();
    expect(signedOut.api.calls).toEqual([]);
  });

  it("opens an app's page from its card", async () => {
    const { user } = show({ "GET /v1/apps": () => json(catalog()), "GET /v1/apps/gmail": () => json(detail()) });

    await user.click(await screen.findByRole("button", { name: /Gmail/ }));

    await waitFor(() => expect(window.location.hash).toBe("#/apps/gmail"));
    expect(await screen.findByRole("heading", { name: "Gmail" })).toBeTruthy();
  });
});

describe("an app's page", () => {
  beforeEach(() => window.history.replaceState(null, "", "/#/apps/gmail"));

  it("shows the header with a folded description and Read more, and the accounts with when they were used", async () => {
    const { user, view } = show({ "GET /v1/apps/gmail": () => json(detail()) });

    expect(await screen.findByRole("heading", { name: "Gmail" })).toBeTruthy();
    const description = view.container.querySelector(".app-description");
    expect(description?.className).toContain("line-clamp-2");
    await user.click(screen.getByRole("button", { name: "Read more" }));
    expect(description?.className).not.toContain("line-clamp-2");
    expect(view.container.querySelector(".app-account")?.textContent).toContain("✓ In use");
    expect(view.container.querySelector(".app-account")?.textContent).toMatch(/Connected .*ago/);
    expect(screen.getByRole("button", { name: "Connect New" })).toBeTruthy();
  });

  it("expands a tool to its description, Tool ID, kind and arguments", async () => {
    const { user, view } = show({ "GET /v1/apps/gmail": () => json(detail()) });
    await screen.findByRole("heading", { name: "Gmail" });

    expect([...view.container.querySelectorAll(".tool-kind")].map((kind) => kind.textContent)).toEqual(["Reads", "Changes", "Sends"]);
    await user.click(screen.getByRole("button", { name: /Search emails/ }));

    const details = view.container.querySelector<HTMLElement>(".tool-details");
    if (!details) throw new Error("the tool did not open");
    expect(within(details).getByText("Find emails with Gmail's search words.")).toBeTruthy();
    expect(details.querySelector(".tool-id")?.textContent).toBe("GMAIL_SEARCH_MESSAGES");
    expect(details.querySelector(".tool-argument")?.textContent).toContain("query");
    expect(details.querySelector(".tool-argument")?.textContent).toContain("required");
    expect(screen.getByRole("button", { name: /Search emails/ }).getAttribute("aria-expanded")).toBe("true");
  });

  it("says a write asks first", async () => {
    const { user, view } = show({ "GET /v1/apps/gmail": () => json(detail()) });
    await screen.findByRole("heading", { name: "Gmail" });

    await user.click(screen.getByRole("button", { name: /Send an email/ }));

    expect(view.container.querySelector(".tool-details")?.textContent).toContain("Sends · asks you first");
  });

  it("searches the tools by title, description or id", async () => {
    const { user, view } = show({ "GET /v1/apps/gmail": () => json(detail()) });
    await screen.findByRole("heading", { name: "Gmail" });

    await user.type(screen.getByRole("searchbox", { name: "Search tools" }), "draft");
    expect([...view.container.querySelectorAll(".tool-row")].map((row) => row.textContent)).toEqual([expect.stringContaining("Create a draft")]);
    await user.clear(screen.getByRole("searchbox", { name: "Search tools" }));
    await user.type(screen.getByRole("searchbox", { name: "Search tools" }), "nothing like it");
    expect(view.container.querySelector(".tools-empty")?.textContent).toBe("No tool matches.");
  });

  it("an app not set up says so, and a team-only app has no list of your own", async () => {
    const { view } = show({ "GET /v1/apps/gmail": () => json(detail({ configured: false, scopes_allowed: ["team"] })) });
    await screen.findByRole("heading", { name: "Gmail" });

    expect(view.container.querySelector(".app-not-set-up")).not.toBeNull();
    expect(screen.queryByText("Yours")).toBeNull();
    expect(screen.getByText("Team")).toBeTruthy();
  });

  it("an app this deployment does not offer is said plainly, without a retry", async () => {
    window.history.replaceState(null, "", "/#/apps/nope");
    show({});

    expect(await screen.findByText("This app is not offered here.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
  });

  it("goes back to the catalog", async () => {
    const { user } = show({ "GET /v1/apps/gmail": () => json(detail()), "GET /v1/apps": () => json(catalog()) });
    await screen.findByRole("heading", { name: "Gmail" });

    await user.click(screen.getByRole("button", { name: "‹ Apps" }));

    await waitFor(() => expect(window.location.hash).toBe("#/apps"));
  });
});

describe("connecting an account", () => {
  beforeEach(() => window.history.replaceState(null, "", "/#/apps/gmail"));
  const none: { yours: object[]; team: object[] } = { yours: [], team: [] };

  it("starts a sign-in for you and sends the browser to the provider, coming back to this app", async () => {
    const assign = vi.fn<(url: string) => void>();
    vi.stubGlobal("location", { assign, hash: "#/apps/gmail", pathname: "/", search: "", href: "http://localhost/#/apps/gmail" });
    const { api, user } = show({
      "GET /v1/apps/gmail": () => json(detail({ accounts: none })),
      "POST /v1/apps/gmail/connections": () => json({ authorize_url: "https://accounts.google.com/o/oauth2/v2/auth?state=s" }),
    });

    await user.click(await screen.findByRole("button", { name: "Connect account" }));

    await waitFor(() => expect(assign).toHaveBeenCalledWith("https://accounts.google.com/o/oauth2/v2/auth?state=s"));
    expect(api.sent("POST /v1/apps/gmail/connections")[0]?.body).toEqual({ scope: "personal", return_to: "/#/apps/gmail" });
  });

  it("offers For you and For your team with their lines, and says why the team is not this person's to connect", async () => {
    const { user } = show({ "GET /v1/apps/gmail": () => json(detail({ can_manage_team: false })) });

    await user.click(await screen.findByRole("button", { name: "Connect for" }));

    const [mine, team] = screen.getAllByRole("menuitem");
    expect(mine?.textContent).toBe("For youOnly you can use this connection");
    expect((team as HTMLButtonElement).disabled).toBe(true);
    expect(team?.textContent).toContain("Only the people your administrator named");
  });

  it("asks a secret app for its secret in a password field, and shows the account once it is accepted", async () => {
    let accounts = none;
    const bot = () => detail({ method: "secret", secret_label: "Bot token", secret_help: "From BotFather.", accounts });
    const { api, user, view } = show({
      "GET /v1/apps/gmail": () => json(bot()),
      "POST /v1/apps/gmail/connections": () => {
        accounts = { yours: [{ id: "b1", name: "@helper_bot", account: "@helper_bot", label: null, status: "active", in_use: true, connected_at: "2026-12-26T00:00:00Z", last_used_at: null, missing_scopes: [], blocked_tools: [] }], team: [] };
        return json(accounts.yours[0], 201);
      },
    });
    await user.click(await screen.findByRole("button", { name: "Connect account" }));

    const field = screen.getByLabelText("Bot token");
    expect((field as HTMLInputElement).type).toBe("password");
    expect(screen.getByText("From BotFather.")).toBeTruthy();
    await user.type(field, "123:abc");
    await user.click(screen.getByRole("button", { name: "Connect" }));

    await waitFor(() => expect(view.container.querySelector(".app-account")?.textContent).toContain("@helper_bot"));
    expect(api.sent("POST /v1/apps/gmail/connections")[0]?.body).toEqual({ scope: "personal", return_to: "/#/apps/gmail", secret: "123:abc" });
    expect(view.container.querySelector(".app-secret-form")).toBeNull();
  });

  it("shows the server's reason when a secret is refused, and keeps the form", async () => {
    const { user, view } = show({
      "GET /v1/apps/gmail": () => json(detail({ method: "secret", secret_label: "Bot token", accounts: none })),
      "POST /v1/apps/gmail/connections": () => json({ detail: "Telegram did not accept this bot token." }, 422),
    });
    await user.click(await screen.findByRole("button", { name: "Connect account" }));
    await user.type(screen.getByLabelText("Bot token"), "nope");
    await user.click(screen.getByRole("button", { name: "Connect" }));

    expect(await screen.findByText("Telegram did not accept this bot token.")).toBeTruthy();
    expect(view.container.querySelector(".app-secret-form")).not.toBeNull();
  });

  it("an app not set up cannot be connected", async () => {
    show({ "GET /v1/apps/gmail": () => json(detail({ configured: false, accounts: none })) });

    expect((await screen.findByRole<HTMLButtonElement>("button", { name: "Connect account" })).disabled).toBe(true);
  });

  it("asks which account when one sign-in gave several, and connects the one picked", async () => {
    window.history.replaceState(null, "", "/#/apps/gmail?choose=the-key&app=gmail");
    const picked: unknown[] = [];
    const { user } = show({
      "GET /v1/apps/gmail": () => json(detail()),
      "GET /v1/apps/gmail/choices/the-key": () => json({ accounts: [{ id: "7/1", name: "Acme Shop" }, { id: "7/2", name: "Acme Cafe" }] }),
      "POST /v1/apps/gmail/choices/the-key": (call) => {
        picked.push(call.body);
        return json(detail().accounts.yours[0], 201);
      },
    });

    await user.click(await screen.findByRole("button", { name: "Acme Cafe" }));

    await waitFor(() => expect(window.location.hash).toBe("#/apps/gmail?connected=gmail"));
    expect(picked).toEqual([{ account_id: "7/2" }]);
    expect(screen.queryByText("Which one should the agent use?")).toBeNull();
  });

  it("says that a choice has run out", async () => {
    window.history.replaceState(null, "", "/#/apps/gmail?choose=old&app=gmail");
    show({ "GET /v1/apps/gmail": () => json(detail()), "GET /v1/apps/gmail/choices/old": () => json({ detail: "That choice has run out. Connect again." }, 404) });

    expect(await screen.findByText("That choice has run out. Connect again.")).toBeTruthy();
  });

  it.each([
    ["connected=gmail", "Connected. The agent can now use Gmail through this account.", false],
    ["connect_error=denied", "You didn't allow access in Gmail, so nothing was connected.", false],
    ["connect_error=browser_mismatch", "That sign-in was started in another browser, so nothing was connected. Start it again here.", false],
    ["connect_error=nothing_shared", "Gmail shared nothing that can be connected here.", false],
    ["connect_error=provider_error", "Gmail had a problem, so nothing was connected. Try again in a moment.", true],
  ])("says what came back from the provider (%s), in words, and only a provider error as a failure", async (query, words, failed) => {
    window.history.replaceState(null, "", `/#/apps/gmail?${query}`);
    const { user, view } = show({ "GET /v1/apps/gmail": () => json(detail()) });

    const said = await screen.findByRole("status");
    expect(said.textContent).toContain(words);
    expect(said.className.includes("bg-danger-soft")).toBe(failed);
    await user.click(screen.getByRole("button", { name: "Dismiss" }));
    await waitFor(() => expect(window.location.hash).toBe("#/apps/gmail"));
    expect(view.container.querySelector(".app-outcome")).toBeNull();
  });
});

describe("the route", () => {
  it("reads the list, its filters and an app from the fragment, and ignores what is not one", () => {
    expect(readRoute("#/apps")).toEqual({ page: "list", q: "", category: null, tab: "all" });
    expect(readRoute("#/apps?q=mail&category=communication&tab=shared")).toEqual({ page: "list", q: "mail", category: "communication", tab: "shared" });
    expect(readRoute("#/apps?tab=everyone")).toEqual({ page: "list", q: "", category: null, tab: "all" });
    expect(readRoute("#/apps/gmail")).toEqual({ page: "app", appId: "gmail", outcome: null });
    expect(readRoute("#/apps/x")).toEqual({ page: "app", appId: "x", outcome: null });
    expect(readRoute("#/apps/gmail?connected=gmail")).toEqual({ page: "app", appId: "gmail", outcome: { connected: "gmail" } });
    expect(readRoute("#/apps/facebook?choose=k&app=facebook")).toEqual({ page: "app", appId: "facebook", outcome: { choose: "k", app: "facebook" } });
    expect(readRoute("#/apps/facebook?choose=k&app=..%2Fx")).toEqual({ page: "app", appId: "facebook", outcome: null });
    expect(readRoute("#/apps/gmail?connect_error=denied")).toEqual({ page: "app", appId: "gmail", outcome: { error: "denied" } });
    expect(readRoute("#/apps/Gmail%2F..")).toEqual({ page: "list", q: "", category: null, tab: "all" });
  });
});

const account = (overrides: object = {}) => ({ id: "c1", name: "Work", account: "lan@example.com", label: "Work", status: "active", in_use: true, connected_at: "2026-12-23T08:00:00Z", last_used_at: null, missing_scopes: [], blocked_tools: [], ...overrides });

describe("managing an account", () => {
  beforeEach(() => window.history.replaceState(null, "", "/#/apps/gmail"));
  const second = account({ id: "c2", name: "lan@example.com", account: "lan@example.com", label: null, in_use: false });
  const page = (overrides: object = {}) => ({ "GET /v1/apps/gmail": () => json(detail({ accounts: { yours: [account(), second], team: [] }, ...overrides })) });

  it("renames with the pencil, starting from the name it has", async () => {
    const { api, user } = show({ ...page(), "PATCH /v1/apps/connections/c1": () => json(account({ name: "Office" })) });

    await user.click(await screen.findByRole("button", { name: "Rename Work" }));
    const field = screen.getByLabelText<HTMLInputElement>("New name for Work");
    expect(field.value).toBe("Work");
    await user.clear(field);
    expect(screen.getByRole<HTMLButtonElement>("button", { name: "Save" }).disabled).toBe(true);
    await user.type(field, " Office ");
    await user.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => expect(screen.queryByLabelText("New name for Work")).toBeNull());
    expect(api.sent("PATCH /v1/apps/connections/c1")[0]?.body).toEqual({ label: "Office" });
  });

  it("offers Use this one only for an account that is not in use, and Disconnect in red", async () => {
    const { api, user } = show({ ...page(), "PATCH /v1/apps/connections/c2": () => json(account()) });

    await user.click(await screen.findByRole("button", { name: "More for Work" }));
    expect(screen.getAllByRole("menuitem").map((entry) => entry.textContent)).toEqual(["Reconnect", "Disconnect"]);
    expect(screen.getByRole("menuitem", { name: "Disconnect" }).className).toContain("text-danger");
    await user.click(screen.getByRole("button", { name: "More for Work" }));
    await user.click(screen.getByRole("button", { name: "More for lan@example.com" }));
    await user.click(screen.getByRole("menuitem", { name: "Use this one" }));

    await waitFor(() => expect(api.sent("PATCH /v1/apps/connections/c2")[0]?.body).toEqual({ in_use: true }));
    await waitFor(() => expect(api.sent("GET /v1/apps/gmail").length).toBeGreaterThan(1));
  });

  it("asks before disconnecting, naming the app and the account, then says what the provider did", async () => {
    const { api, user, view } = show({ ...page(), "DELETE /v1/apps/connections/c1": () => json({ revoked_at_provider: false, still_used: false }) });

    await user.click(await screen.findByRole("button", { name: "More for Work" }));
    await user.click(screen.getByRole("menuitem", { name: "Disconnect" }));
    expect(view.container.querySelector(".app-disconnect-confirm")?.textContent).toContain("Disconnect Work (lan@example.com) from Gmail? The agent loses access to it.");
    expect(api.sent("DELETE /v1/apps/connections/c1")).toHaveLength(0);
    await user.click(screen.getByRole("button", { name: "Disconnect Work" }));

    await waitFor(() => expect(view.container.querySelector(".app-disconnected")?.textContent).toContain("Gmail did not confirm that access was withdrawn"));
  });

  it("names the tools the agent can't use when something was left unticked at the provider", async () => {
    const partial = account({ missing_scopes: ["https://www.googleapis.com/auth/calendar.freebusy"], blocked_tools: ["Find free time"] });
    const { view } = show(page({ accounts: { yours: [partial, second], team: [] } }));

    await screen.findByRole("button", { name: "More for Work" });
    const said = [...view.container.querySelectorAll(".app-account-partial")].map((line) => line.textContent);
    expect(said).toEqual(["Not everything was allowed, so the agent can't use: Find free time. Reconnect and allow every item to fix it."]);
  });

  it("says why Google still lists the access when another account here uses the same sign-in", async () => {
    const { user, view } = show({ ...page(), "DELETE /v1/apps/connections/c1": () => json({ revoked_at_provider: null, still_used: true }) });

    await user.click(await screen.findByRole("button", { name: "More for Work" }));
    await user.click(screen.getByRole("menuitem", { name: "Disconnect" }));
    await user.click(screen.getByRole("button", { name: "Disconnect Work" }));

    await waitFor(() => expect(view.container.querySelector(".app-disconnected")?.textContent).toContain("another account connected here uses the same sign-in"));
  });

  it("says a pasted token still works after it is forgotten here, and where to replace it", async () => {
    const bot = { ...page(), "GET /v1/apps/gmail": () => json(detail({ method: "secret", secret_label: "Bot token", secret_help: "Write /token to @BotFather.", accounts: { yours: [account({}), second], team: [] } })) };
    const { user, view } = show({ ...bot, "DELETE /v1/apps/connections/c1": () => json({ revoked_at_provider: null, still_used: false }) });

    await user.click(await screen.findByRole("button", { name: "More for Work" }));
    await user.click(screen.getByRole("menuitem", { name: "Disconnect" }));
    await user.click(screen.getByRole("button", { name: "Disconnect Work" }));

    await waitFor(() => expect(view.container.querySelector(".app-disconnected")?.textContent).toContain("The bot token itself still works for whoever has it, until it is replaced where it was made. Write /token to @BotFather."));
  });

  it("reconnects through the provider's page and comes back to this app", async () => {
    const assign = vi.fn<(url: string) => void>();
    vi.stubGlobal("location", { assign, hash: "#/apps/gmail", pathname: "/", search: "", href: "http://localhost/#/apps/gmail" });
    const { api, user } = show({ ...page(), "POST /v1/apps/connections/c1/reconnect": () => json({ authorize_url: "https://accounts.google.com/o?state=s" }) });

    await user.click(await screen.findByRole("button", { name: "More for Work" }));
    await user.click(screen.getByRole("menuitem", { name: "Reconnect" }));

    await waitFor(() => expect(assign).toHaveBeenCalledWith("https://accounts.google.com/o?state=s"));
    expect(api.sent("POST /v1/apps/connections/c1/reconnect")[0]?.body).toEqual({ return_to: "/#/apps/gmail" });
  });

  it("keeps the real account beside a rename, so a person knows which mailbox it is", async () => {
    const { view } = show(page());

    await screen.findByText("Work");
    expect([...view.container.querySelectorAll(".app-account-real")].map((real) => real.textContent)).toEqual(["lan@example.com"]);
  });

  it("shows the team's account without controls to someone who may not manage it", async () => {
    show(page({ accounts: { yours: [], team: [account()] } }));

    expect(await screen.findByText("Work")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Rename|More for/ })).toBeNull();
  });

  it("says a reconnect as somebody else changed nothing, and that is not a failure", () => {
    expect(outcomeText({ error: "other_account" }, "Gmail")).toEqual({ text: expect.stringContaining("different account"), failed: false });
  });
});

describe("team accounts", () => {
  beforeEach(() => window.history.replaceState(null, "", "/#/apps/gmail"));

  it("offers + Share under Team to someone who may manage it, and connects for the team", async () => {
    const assign = vi.fn<(url: string) => void>();
    vi.stubGlobal("location", { assign, hash: "#/apps/gmail", pathname: "/", search: "", href: "http://localhost/#/apps/gmail" });
    const { api, user } = show({
      "GET /v1/apps/gmail": () => json(detail({ can_manage_team: true })),
      "POST /v1/apps/gmail/connections": () => json({ authorize_url: "https://accounts.google.com/o?state=s" }),
    });

    await user.click(await screen.findByRole("button", { name: "+ Share" }));

    await waitFor(() => expect(assign).toHaveBeenCalled());
    expect(api.sent("POST /v1/apps/gmail/connections")[0]?.body).toEqual({ scope: "team", return_to: "/#/apps/gmail" });
  });

  it("has no + Share for anyone else", async () => {
    show({ "GET /v1/apps/gmail": () => json(detail()) });

    await screen.findByText("Team");
    expect(screen.queryByRole("button", { name: "+ Share" })).toBeNull();
  });

  it("a team-only app has no For you, and tells someone who may not connect it why", async () => {
    const { user } = show({ "GET /v1/apps/gmail": () => json(detail({ scopes_allowed: ["team"] })) });

    const connect = await screen.findByRole<HTMLButtonElement>("button", { name: "Connect New" });
    expect(connect.disabled).toBe(true);
    expect(connect.title).toContain("Only the people your administrator named");
    await user.click(screen.getByRole("button", { name: "Connect for" }));
    expect(screen.getAllByRole("menuitem").map((entry) => entry.textContent)).toEqual([expect.stringContaining("For your team")]);
  });
});
