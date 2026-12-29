// The Connectors page, as a person uses it, against a fake API.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { fakeApi, json } from "@/test/fakeApi";
import { ConnectorsPage } from "./ConnectorsPage";

afterEach(() => vi.unstubAllGlobals());

const agents = [
  { id: "ops", name: "Ops Copilot" },
  { id: "support", name: "Tier-1 Support Copilot" },
];
const connector = (overrides: object = {}) => ({
  id: "c1",
  kind: "slack",
  name: "#ops-alerts",
  webhook_hint: "1234",
  domains: ["ops"],
  enabled: true,
  updated_by: "alice",
  updated_at: "2026-12-05T00:00:00Z",
  ...overrides,
});

function show(routes: Parameters<typeof fakeApi>[0], props: { signedOut?: boolean } = {}) {
  const api = fakeApi(routes);
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const view = render(
    <QueryClientProvider client={queryClient}>
      <ConnectorsPage ready signedOut={props.signedOut ?? false} agents={agents} />
    </QueryClientProvider>,
  );
  return { api, user: userEvent.setup(), view };
}

describe("the Slack notices page", () => {
  it("lists a channel with the end of its URL and the agents it carries, and never the URL", async () => {
    const { view } = show({ "GET /v1/connectors": () => json({ connectors: [connector()], can_edit: true }) });

    expect(await screen.findByText("#ops-alerts")).toBeTruthy();
    expect(view.container.querySelector(".connector-row")?.textContent).toContain("Slack · …1234");
    expect(view.container.querySelector(".connector-row")?.textContent).toContain("Notices from: Ops Copilot");
    expect(view.container.textContent).not.toContain("hooks.slack.com/services/T");
  });

  it("says what an empty list means", async () => {
    const { view } = show({ "GET /v1/connectors": () => json({ connectors: [], can_edit: true }) });

    await waitFor(() => expect(view.container.querySelector(".connectors-empty")).not.toBeNull());
  });

  it("adds a channel: the URL goes in a password field, no agent ticked means every agent, and the list is read again", async () => {
    let listed = [] as object[];
    const { api, user, view } = show({
      "GET /v1/connectors": () => json({ connectors: listed, can_edit: true }),
      "POST /v1/connectors": ({ body }) => {
        listed = [connector({ id: "c2", name: (body as { name: string }).name, domains: [], webhook_hint: "9999" })];
        return json(listed[0], 201);
      },
    });
    await user.click(await screen.findByRole("button", { name: "Add a Slack channel" }));
    const url = view.container.querySelector("#connectorUrl") as HTMLInputElement;
    expect(url.type).toBe("password");
    await user.type(view.container.querySelector("#connectorName") as HTMLInputElement, "#sales");
    await user.type(url, "https://hooks.slack.com/services/T0/B0/abcdefgh9999");
    expect(screen.getByText("None ticked: every agent's notices are sent.")).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Add channel" }));

    expect(await screen.findByText("#sales")).toBeTruthy();
    expect(api.sent("POST /v1/connectors")[0]?.body).toEqual({ kind: "slack", name: "#sales", webhook_url: "https://hooks.slack.com/services/T0/B0/abcdefgh9999", domains: [], enabled: true });
    expect(view.container.querySelector("#connectorForm")).toBeNull();
  });

  it("shows the server's reason when a URL is refused, and keeps the form", async () => {
    const { user, view } = show({
      "GET /v1/connectors": () => json({ connectors: [], can_edit: true }),
      "POST /v1/connectors": () => json({ detail: "that is not a Slack incoming-webhook URL (https://hooks.slack.com/services/...)" }, 422),
    });
    await user.click(await screen.findByRole("button", { name: "Add a Slack channel" }));
    await user.type(view.container.querySelector("#connectorName") as HTMLInputElement, "#x");
    await user.type(view.container.querySelector("#connectorUrl") as HTMLInputElement, "https://evil.example/x");
    await user.click(screen.getByRole("button", { name: "Add channel" }));

    expect((await screen.findByRole("alert")).textContent).toContain("not a Slack incoming-webhook URL");
    expect(view.container.querySelector("#connectorForm")).not.toBeNull();
  });

  it("edits without the URL: an empty field sends null, which keeps the stored one", async () => {
    const { api, user, view } = show({
      "GET /v1/connectors": () => json({ connectors: [connector()], can_edit: true }),
      "PUT /v1/connectors/c1": ({ body }) => json(connector(body as object)),
    });
    await user.click(await screen.findByRole("button", { name: "Edit" }));
    const url = view.container.querySelector("#connectorUrl") as HTMLInputElement;
    expect(url.placeholder).toContain("…1234");
    expect(url.required).toBe(false);
    await user.click(screen.getByLabelText("Tier-1 Support Copilot"));
    await user.click(screen.getByRole("button", { name: "Save changes" }));

    await waitFor(() => expect(api.sent("PUT /v1/connectors/c1")).toHaveLength(1));
    expect(api.sent("PUT /v1/connectors/c1")[0]?.body).toEqual({ name: "#ops-alerts", webhook_url: null, domains: ["ops", "support"], enabled: true });
  });

  it("sends a test and says whether Slack took it, or why not", async () => {
    let answer = { delivered: true, detail: null } as { delivered: boolean; detail: string | null };
    const { user, view } = show({
      "GET /v1/connectors": () => json({ connectors: [connector()], can_edit: true }),
      "POST /v1/connectors/c1/test": () => json(answer),
    });
    await user.click(await screen.findByRole("button", { name: "Send a test" }));
    await waitFor(() => expect(view.container.querySelector(".connector-result")?.textContent).toContain("Delivered"));

    answer = { delivered: false, detail: "Slack answered 404" };
    await user.click(screen.getByRole("button", { name: "Send a test" }));
    await waitFor(() => expect(view.container.querySelector(".connector-result")?.textContent).toBe("Not delivered: Slack answered 404"));
  });

  it("removes a channel only after a second click", async () => {
    let listed = [connector()];
    const { api, user } = show({
      "GET /v1/connectors": () => json({ connectors: listed, can_edit: true }),
      "DELETE /v1/connectors/c1": () => {
        listed = [];
        return new Response(null, { status: 204 });
      },
    });
    await user.click(await screen.findByRole("button", { name: "Remove" }));
    expect(api.sent("DELETE /v1/connectors/c1")).toHaveLength(0);
    await user.click(screen.getByRole("button", { name: "Keep it" }));
    expect(api.sent("DELETE /v1/connectors/c1")).toHaveLength(0);
    await user.click(screen.getByRole("button", { name: "Remove" }));
    await user.click(screen.getByRole("button", { name: "Remove for good" }));

    await waitFor(() => expect(screen.queryByText("#ops-alerts")).toBeNull());
    expect(api.sent("DELETE /v1/connectors/c1")).toHaveLength(1);
  });

  it("turns a channel off with one click, keeping everything else", async () => {
    const { api, user } = show({
      "GET /v1/connectors": () => json({ connectors: [connector()], can_edit: true }),
      "PUT /v1/connectors/c1": ({ body }) => json(connector(body as object)),
    });
    await user.click(await screen.findByRole("button", { name: "Turn off" }));

    await waitFor(() => expect(api.sent("PUT /v1/connectors/c1")).toHaveLength(1));
    expect(api.sent("PUT /v1/connectors/c1")[0]?.body).toEqual({ name: "#ops-alerts", webhook_url: null, domains: ["ops"], enabled: false });
  });

  it("is read-only for a person the deployment does not let change connectors", async () => {
    const { view } = show({ "GET /v1/connectors": () => json({ connectors: [connector()], can_edit: false }) });

    expect(await screen.findByText("#ops-alerts")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Add a Slack channel" })).toBeNull();
    const row = view.container.querySelector(".connector-row") as HTMLElement;
    expect(within(row).queryByRole("button")).toBeNull();
    expect(view.container.textContent).toContain("limits that to named people");
  });

  it("asks a signed-out person to sign in and reads nothing", async () => {
    const { api, view } = show({}, { signedOut: true });

    expect(view.container.textContent).toContain("Sign in to see and change");
    expect(api.calls).toHaveLength(0);
  });

  it("can retry a list that did not load", async () => {
    let fails = true;
    const { user } = show({ "GET /v1/connectors": () => (fails ? json({ detail: "down" }, 503) : json({ connectors: [connector()], can_edit: true })) });
    await user.click(await screen.findByRole("button", { name: "Retry" }));
    fails = false;
    await user.click(screen.getByRole("button", { name: "Retry" }));

    expect(await screen.findByText("#ops-alerts")).toBeTruthy();
  });

  it("says plainly that a channel cannot answer an approval, and where one is answered", async () => {
    show({ "GET /v1/connectors": () => json({ connectors: [], can_edit: true }) });

    expect(await screen.findByText(/A channel here only carries notices: it cannot answer an approval/)).toBeTruthy();
    expect(screen.getByText(/under "Needs you"/)).toBeTruthy();
    expect(screen.getByText(/\/agent login/)).toBeTruthy();
  });
});
