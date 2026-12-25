// The Apps pages, as a person uses them, against a fake API (specs/038 US1).
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fakeApi, json } from "@/test/fakeApi";
import { AppsPages } from "./AppsPages";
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
  name: "Gmail",
  category: "communication",
  description: LONG,
  logo_url: "/v1/apps/gmail/logo",
  configured: true,
  method: "oauth2",
  scopes_allowed: ["personal", "team"],
  can_manage_team: false,
  accounts: {
    yours: [{ id: "c1", name: "Work", label: "Work", status: "active", in_use: true, connected_at: "2026-12-23T08:00:00Z", last_used_at: null, missing_scopes: [] }],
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

  it("shows the header with a folded description and Read more, the accounts, and a Connect button that waits", async () => {
    const { user, view } = show({ "GET /v1/apps/gmail": () => json(detail()) });

    expect(await screen.findByRole("heading", { name: "Gmail" })).toBeTruthy();
    const description = view.container.querySelector(".app-description");
    expect(description?.className).toContain("line-clamp-2");
    await user.click(screen.getByRole("button", { name: "Read more" }));
    expect(description?.className).not.toContain("line-clamp-2");
    expect(view.container.querySelector(".app-account")?.textContent).toContain("✓ In use");
    expect(screen.getByRole<HTMLButtonElement>("button", { name: "Connect account" }).disabled).toBe(true);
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

describe("the route", () => {
  it("reads the list, its filters and an app from the fragment, and ignores what is not one", () => {
    expect(readRoute("#/apps")).toEqual({ page: "list", q: "", category: null, tab: "all" });
    expect(readRoute("#/apps?q=mail&category=communication&tab=shared")).toEqual({ page: "list", q: "mail", category: "communication", tab: "shared" });
    expect(readRoute("#/apps?tab=everyone")).toEqual({ page: "list", q: "", category: null, tab: "all" });
    expect(readRoute("#/apps/gmail")).toEqual({ page: "app", appId: "gmail" });
    expect(readRoute("#/apps/Gmail%2F..")).toEqual({ page: "list", q: "", category: null, tab: "all" });
  });
});
