// The knowledge pages as an editor and a reader use them, against a fake API.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { fakeApi, json } from "@/test/fakeApi";
import { KnowledgePages } from "./KnowledgePages";

afterEach(() => {
  vi.unstubAllGlobals();
  window.location.hash = "";
});

const page = (id: string, title: string, more: object = {}) => ({
  id, title, domains: null, question: null, published_version: 1, accepted: 1, waiting: 0, conflicts: 0, gone: 0, unsourced: 0, unpublished_changes: false, updated_at: "2026-12-30T09:00:00Z", ...more,
});
const fact = (id: string, statement: string, more: object = {}) => ({
  id, page_id: "p1", page_title: "Business travel", statement, state: "waiting", relation: "new", other: null, document_id: "d1", document_title: "march.pdf", quote: `${statement} (as written)`,
  effective_on: null, said_by: null, gone: false, created_at: null, ...more,
});
const line = (fact_id: string, statement: string, more: object = {}) => ({
  fact_id, statement, effective_on: null, before: [], said_by: null, sources: [{ fact_id, document_id: "d0", title: "travel.pdf", quote: `${statement} (as written)` }], ...more,
});
const old = fact("f0", "Hotels: 220 dollars.", { state: "accepted", document_title: "travel.pdf" });
const change = fact("f1", "Hotels: 260 dollars.", { relation: "replaces", other: old, effective_on: "2027-03-01" });
const travel = page("p1", "Business travel", { waiting: 1, conflicts: 1 });
const DECIDE = "POST /v1/knowledge/facts/f1/decide";

function show(hash: string, routes: Parameters<typeof fakeApi>[0] = {}, { editor = true, pages = [travel, page("p2", "Flights")] } = {}) {
  window.location.hash = hash;
  const api = fakeApi({ "GET /v1/knowledge/pages": () => json({ can_edit: editor, reads_documents: true, pages }), ...routes });
  const view = render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <KnowledgePages names={{ support: "Support Copilot" }} />
    </QueryClientProvider>,
  );
  const all = (selector: string) => [...view.container.querySelectorAll(selector)].map((item) => item.textContent ?? "");
  return { api, user: userEvent.setup(), all, container: view.container, side: () => within(screen.getByRole("complementary", { name: "Knowledge pages" })) };
}

const detail = (more: object = {}) => ({ can_edit: false, page: page("p1", "Business travel"), lines: [line("f0", "Hotels: 220 dollars.")], published_at: "2026-12-30T09:00:00Z", published_by: "Kim", draft: null, facts: [], versions: [], ...more });
const review = (...facts: object[]) => ({ "GET /v1/knowledge/review": () => json({ can_edit: true, facts, more: false }) });
const draft = (statement: string, more: object = {}) => ({ statement, quote: `We agreed: ${statement}`, said_by: "Bo", page_title: "Business travel", relation: "new", other: null, ...more });
const doc = (id: string, title: string, more: object) => ({ id, title, domains: null, status: "read", queued_at: "2026-12-30T09:00:00Z", read_at: null, facts: 0, dropped: 0, unread: 0, changed: false, error: null, ...more });

describe("the list of pages", () => {
  it("puts what needs an editor first, says what it needs, and offers to start one", async () => {
    const { all } = show("#/knowledge", {}, { pages: [page("p2", "Flights", { domains: ["support"] }), travel] });
    await waitFor(() => expect(all(".knowledge-item")).toHaveLength(2));
    const [first, second] = all(".knowledge-item");
    expect(first).toContain("Business travel");
    expect(first).toContain("1 contradiction to settle");
    expect(second).toContain("Support Copilot");
    expect(all(".knowledge-needs")).toHaveLength(1);
    expect(screen.getAllByRole("link", { name: "Start a page" }).map((start) => start.getAttribute("href"))).toEqual(["#/knowledge/new", "#/knowledge/new"]);
  });

  it("shows a reader the pages and the map, and nothing of the review", async () => {
    const { all, side } = show("#/knowledge", {}, { editor: false, pages: [page("p2", "Flights")] });
    await waitFor(() => expect(all(".knowledge-item")).toHaveLength(1));
    expect(side().getByRole("link", { name: "Flights" }).getAttribute("href")).toBe("#/knowledge/pages/p2");
    expect(within(side().getByRole("navigation", { name: "Knowledge" })).getAllByRole("link").map((tab) => tab.textContent)).toEqual(["All pages", "Map"]);
    expect(screen.queryByRole("link", { name: "Start a page" })).toBeNull();
  });

  it("stays beside an open page, with that one marked, and finds a page by its name", async () => {
    const { all, side, user } = show("#/knowledge/pages/p1", { "GET /v1/knowledge/pages/p1": () => json(detail()) }, { pages: [travel, page("p2", "Hợp đồng"), page("p3", "Parking", { published_version: null })] });
    await waitFor(() => expect(all(".knowledge-side-page")).toEqual(["Business travel", "Hợp đồng", "ParkingDraft"]));
    expect(side().getByRole("link", { current: "page" }).textContent).toBe("Business travel");
    await user.type(side().getByRole("searchbox", { name: "Search pages" }), "hop dong");
    expect(all(".knowledge-side-page")).toEqual(["Hợp đồng"]);
    await user.type(side().getByRole("searchbox", { name: "Search pages" }), "x");
    expect(side().getByText("No page has “hop dongx” in its title.")).toBeTruthy();
  });
});

const searchBox = (side: ReturnType<typeof show>["side"]) => side().getByRole("searchbox", { name: "Search pages" });

describe("searching inside the pages", () => {
  const open = { "GET /v1/knowledge/pages/p1": () => json(detail()) };

  it("finds lines as well as titles, asks once the typing stops, and opens the page at the line", async () => {
    const hits = [{ page_id: "p2", title: "Flights", lines: [{ fact_id: "f7", statement: "Hotels near the airport are paid." }], more: 2 }];
    const { api, side, user, all } = show("#/knowledge/pages/p1", { ...open, "GET /v1/knowledge/search": () => json({ hits }) });
    await user.type(await waitFor(() => searchBox(side)), "hotels");
    await waitFor(() => expect(all(".knowledge-hit")).toEqual(["FlightsHotels near the airport are paid.and 2 more"]));
    expect(api.calls.filter((call) => call.url.includes("/v1/knowledge/search"))).toHaveLength(1);
    expect(side().getByRole("link", { name: "Hotels near the airport are paid." }).getAttribute("href")).toBe("#/knowledge/pages/p2?line=f7");
  });

  it("says when no line has the words, and asks nothing for one letter", async () => {
    const { api, side, user } = show("#/knowledge/pages/p1", { ...open, "GET /v1/knowledge/search": () => json({ hits: [] }) });
    await user.type(await waitFor(() => searchBox(side)), "z");
    expect(side().queryByRole("region", { name: "In the text" })).toBeNull();
    await user.type(searchBox(side), "z");
    expect(await side().findByText("No line has these words.")).toBeTruthy();
    expect(api.calls.filter((call) => call.url.includes("/v1/knowledge/search"))).toHaveLength(1);
  });
});

const reading = (lines: object[], more: object = {}) => show("#/knowledge/pages/p1", { "GET /v1/knowledge/pages/p1": () => json(detail({ lines, ...more })) }, { editor: Boolean((more as { can_edit?: boolean }).can_edit) });

describe("one page", () => {
  it("reads as an article, and a source's number opens the document's own words with a way to them", async () => {
    const march = { fact_id: "f9", document_id: "d9", title: "march.pdf", quote: "Trains, second class." };
    const lines = [line("f0", "Hotels: 220 dollars."), line("f4", "Trains: second class.", { sources: [march] }), line("f3", "Ask Bo first.", { said_by: "Kim", sources: [] })];
    const { all, user } = reading(lines);
    await waitFor(() => expect(all(".knowledge-line")).toEqual(["Hotels: 220 dollars.1", "Trains: second class.2", "Ask Bo first.Stated by Kim. No document says this."]));
    expect(all(".knowledge-sources li")).toEqual(["1. travel.pdf", "2. march.pdf"]);
    expect(all(".knowledge-quote")).toEqual([]);

    const number = screen.getByRole("button", { name: "Source 2: march.pdf" });
    await user.click(number);
    expect(all(".knowledge-quote")).toEqual(["“Trains, second class.”march.pdf"]);
    expect(screen.getByRole("link", { name: "Show it in the document" }).getAttribute("href")).toBe("#/knowledge/documents/d9?quote=f9");
    await user.click(number);
    expect(all(".knowledge-quote")).toEqual([]);
    for (const name of ["Publish", "Add", "Take it away from readers"]) expect(screen.queryByRole("button", { name })).toBeNull();
    expect(screen.queryByRole("link", { name: "Edit" })).toBeNull();
  });

  it("puts lines under their document's headings, and leaves out a heading that is over all of them", async () => {
    const { container, all } = reading([line("a", "Ask first."), line("b", "Hotels: 220.", { section: "Hotels" }), line("c", "Breakfast too.", { section: "HOTELS" }), line("d", "Second class.", { section: "Trains" })]);
    await waitFor(() => expect(all(".knowledge-lines h3")).toEqual(["Hotels", "Trains"]));
    expect([...container.querySelectorAll(".knowledge-lines section")].map((section) => section.querySelectorAll("li").length)).toEqual([1, 2, 1]);
    cleanup();
    const one = reading([line("b", "Hotels: 220.", { section: "Hotels" })]);
    await waitFor(() => expect(one.all(".knowledge-line")).toHaveLength(1));
    expect(one.all(".knowledge-lines h3")).toEqual([]);
  });

  it("keeps what is out of date behind a click, and shows what still holds until a later date", async () => {
    const before = [{ statement: "Hotels: 220 dollars." }];
    const { all, user } = reading([line("f1", "Hotels: 260 dollars.", { effective_on: "2020-03-01", before }), line("f2", "Meals: 70 dollars.", { effective_on: "2999-03-01", before: [{ statement: "Meals: 60 dollars." }] })]);
    await waitFor(() => expect(all(".knowledge-line")).toHaveLength(2));
    expect(all(".knowledge-line")[0]).not.toContain("220");
    expect(all(".knowledge-line")[1]).toContain("Until then: Meals: 60 dollars.");
    await user.click(screen.getByRole("button", { name: /^Since/ }));
    expect(all(".knowledge-line")[0]).toContain("Before: Hotels: 220 dollars.");
  });

  it("gives an editor the same page to read, with what it needs and Edit beside it", async () => {
    const { container, all } = reading([line("f0", "Hotels: 220 dollars.")], { can_edit: true, page: travel, draft: [], facts: [change] });
    expect((await screen.findByRole("link", { name: "Edit" })).getAttribute("href")).toBe("#/knowledge/pages/p1/edit");
    expect(all(".knowledge-page .knowledge-needs")).toEqual(["1 contradiction to settle · Look at it"]);
    expect(container.querySelector(".fact-card")).toBeNull();
  });

  it("opens a page nobody published yet for its editor to work on", async () => {
    reading([], { can_edit: true, page: page("p1", "Business travel", { published_version: null }), draft: [line("f0", "Hotels: 220 dollars.")] });
    expect(await screen.findByText("Nobody can read this yet")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Publish" })).toBeTruthy();
    expect(screen.queryByRole("link", { name: "Done" })).toBeNull();
  });

  it("shows an editor what publishing changes, and publishes the version they were looking at", async () => {
    const next = [line("f1", "Hotels: 260 dollars."), line("f4", "Trains: second class.")];
    const lines = [line("f1", "Hotels: 220 dollars."), line("f5", "Taxis are paid back.")];
    const { api, user, container, all } = show("#/knowledge/pages/p1/edit", {
      "GET /v1/knowledge/pages/p1": () => json(detail({ can_edit: true, page: page("p1", "Business travel", { published_version: 3, unpublished_changes: true }), lines, draft: next })),
      "POST /v1/knowledge/pages/p1/publish": () => json({ detail: "Somebody published meanwhile." }, 409),
    });
    const publish = await screen.findByRole("button", { name: "Publish" });
    expect(all(".knowledge-draft .knowledge-line").map((text) => text.slice(0, 9))).toEqual(["ChangedHo", "NewTrains"]);
    expect(container.textContent).toContain("Taken off: Taxis are paid back.");
    await user.click(publish);
    expect((await screen.findByRole("alert")).textContent).toContain("Somebody published meanwhile.");
    expect(api.sent("POST /v1/knowledge/pages/p1/publish")[0]?.body).toEqual({ expected_version: 3 });
  });

  it("links another page's title inside a line, as it is written there, and leaves the rest of the words alone", async () => {
    const mentions = [{ page_id: "p2", words: "FLIGHTS" }, { page_id: "p3", words: "Parking" }];
    const { all } = reading([line("f0", "Ask before FLIGHTS. Parking is paid back.", { mentions, sources: [] }), line("f1", "Flights again.", { sources: [] })]);
    await waitFor(() => expect(all(".knowledge-line")).toEqual(["Ask before FLIGHTS. Parking is paid back.", "Flights again."]));
    expect([...document.querySelectorAll(".knowledge-mention")].map((link) => [link.textContent, link.getAttribute("href")])).toEqual([["FLIGHTS", "#/knowledge/pages/p2"], ["Parking", "#/knowledge/pages/p3"]]);
  });

  it("marks the line its address asks for, and only that one", async () => {
    const lines = [line("f0", "Hotels: 220 dollars.", { sources: [] }), line("f1", "Ask first.", { sources: [] })];
    const { all } = show("#/knowledge/pages/p1?line=f1", { "GET /v1/knowledge/pages/p1": () => json(detail({ lines })) });
    await waitFor(() => expect(all(".knowledge-line[aria-current=true]")).toEqual(["Ask first."]));
  });

  it("says at its foot which pages lead to it and why, and shows nothing when none does", async () => {
    const pages = [{ page_id: "p2", title: "Flights", names_this: true, documents: [], conflicts: 0 }, { page_id: "p3", title: "Parking", names_this: false, documents: ["travel.pdf", "march.pdf"], conflicts: 1 }];
    const routes = { "GET /v1/knowledge/pages/p1": () => json(detail()), "GET /v1/knowledge/pages/p1/related": () => json({ pages }) };
    const { all } = show("#/knowledge/pages/p1", routes);
    await waitFor(() => expect(all(".knowledge-related li")).toEqual(["Flights · names this page", "Parking · 1 contradiction · both in travel.pdf, march.pdf"]));
    expect(screen.getByRole("link", { name: "See them on the map" }).getAttribute("href")).toBe("#/knowledge/map?around=p1");
    cleanup();
    const alone = show("#/knowledge/pages/p1", { ...routes, "GET /v1/knowledge/pages/p1/related": () => json({ pages: [] }) });
    await waitFor(() => expect(alone.all(".knowledge-line")).toHaveLength(1));
    expect(alone.container.querySelector(".knowledge-related")).toBeNull();
  });

  it("does not say whether a page it may not show exists", async () => {
    show("#/knowledge/pages/p9", {}, { editor: false });
    expect(await screen.findByText(/does not exist, is not published, or is not yours/)).toBeTruthy();
  });
});

describe("the review", () => {
  it("shows a change beside what it would replace, uses it, and takes that back", async () => {
    let waiting = [fact("f2", "Meals: 60 dollars."), change];
    const { api, user, all } = show("#/knowledge/review", {
      "GET /v1/knowledge/review": () => json({ can_edit: true, facts: waiting, more: false }),
      [DECIDE]: () => {
        waiting = waiting.length === 2 ? waiting.slice(0, 1) : [...waiting, change];
        return json(change);
      },
    });
    await waitFor(() => expect(all(".fact-card")).toHaveLength(2));
    const [first] = all(".fact-card");
    for (const words of ["This would replace", "NowHotels: 220 dollars.", "NewHotels: 260 dollars.", "travel.pdf", "march.pdf"]) expect(first).toContain(words);

    await user.click(screen.getByRole("button", { name: "Use the new one" }));
    await waitFor(() => expect(all(".fact-card")).toHaveLength(1));
    expect(api.sent(DECIDE)[0]?.body).toEqual({ decision: "accept", replaces: true, statement: null, page_id: null });
    await user.click(screen.getByRole("button", { name: "Undo" }));
    await waitFor(() => expect(all(".fact-card")).toHaveLength(2));
    expect(api.sent(DECIDE).at(-1)?.body).toEqual({ decision: "reopen", replaces: false });
    expect(screen.queryByRole("button", { name: "Undo" })).toBeNull();
  });

  it("does not call a statement that waits too what the page says", async () => {
    show("#/knowledge/review", review({ ...change, other: { ...old, state: "waiting" } }));
    expect(await screen.findByText("This would replace a statement that waits for you too.")).toBeTruthy();
    expect(screen.getByText("Also waiting")).toBeTruthy();
  });

  it("sends the editor's wording and the page they chose, among pages the same people read", async () => {
    const pages = [travel, page("p2", "Flights"), page("p3", "For customers", { domains: ["support-public"] })];
    const { api, user } = show("#/knowledge/review", { ...review(fact("f1", "Hotels: 260 dollars.")), [DECIDE]: () => json(change) }, { pages });
    await user.click(await screen.findByRole("button", { name: "Reword" }));
    const words = screen.getByLabelText(/Your wording/);
    await user.clear(words);
    expect(screen.getByRole<HTMLButtonElement>("button", { name: "Accept" }).disabled).toBe(true);
    await user.type(words, "Hotels cost at most 260 dollars.");
    const choice = screen.getByLabelText("Page");
    expect(within(choice).getAllByRole("option").map((option) => option.textContent)).toEqual(["Business travel", "Flights"]);
    await user.selectOptions(choice, "Flights");
    await user.click(screen.getByRole("button", { name: "Accept" }));
    await waitFor(() => expect(api.sent(DECIDE)[0]?.body).toEqual({ decision: "accept", replaces: false, statement: "Hotels cost at most 260 dollars.", page_id: "p2" }));
  });

  it("says a line is out of date, and that keeping it makes it the editor's word", async () => {
    const { api, user } = show("#/knowledge/review", { ...review({ ...change, state: "accepted", gone: true }), [DECIDE]: () => json({ detail: "Somebody decided first." }, 409) });
    expect(await screen.findByText(/no longer says this, so it is off the page/)).toBeTruthy();
    expect(screen.queryByText(/This would replace/)).toBeNull();
    await user.click(screen.getByRole("button", { name: "Keep it as my own statement" }));
    expect((await screen.findByRole("alert")).textContent).toContain("Somebody decided first.");
    expect(api.sent(DECIDE)[0]?.body).toMatchObject({ decision: "accept", replaces: false });
  });
});

describe("the documents", () => {
  it("says how each reading went and links to what it changes", async () => {
    const documents = [doc("d1", "march.pdf", { facts: 3, dropped: 1, changed: true }), doc("d2", "scan.pdf", { status: "failed", error: "the model did not answer" })];
    const { all } = show("#/knowledge/documents", { "GET /v1/knowledge/documents": () => json({ can_edit: true, documents }) });
    await waitFor(() => expect(all(".knowledge-document")).toHaveLength(2));
    const [march, scan] = all(".knowledge-document");
    for (const words of ["A newer version", "3 statements", "1 left out"]) expect(march).toContain(words);
    expect(scan).toContain("Could not be read: the model did not answer");
    expect(screen.getAllByRole("link", { name: "What it changes" }).map((link) => link.getAttribute("href"))).toEqual(["#/knowledge/documents/d1/changes"]);
    expect(screen.getByRole("link", { name: "march.pdf" }).getAttribute("href")).toBe("#/knowledge/documents/d1");
  });

  const blocks = [
    { kind: "heading", level: 1, first: 0, sentences: ["Travel"] },
    { kind: "text", first: 1, sentences: ["Hotels cost **220** dollars.", "Breakfast is included.", "Ask ![us](https://evil.example/x.png) first."] },
    { kind: "bullet", first: 4, sentences: ["Trains."] },
    { kind: "bullet", first: 5, sentences: ["Buses."] },
    { kind: "row", first: 6, sentences: ["| Plan | Price |"] },
    { kind: "row", first: 7, sentences: ["| Pro | 29 |"] },
  ];
  const text = (more: object = {}) => ({ id: "d1", title: "travel.md", domains: null, queued_at: "2026-12-30T09:00:00Z", unread: 0, can_edit: false, blocks, quotes: [{ fact_id: "f0", page_id: "p1", page_title: "Business travel", first: 1, last: 2 }], ...more });

  it("shows a document as a document, marks what a page quotes, and goes to the sentence that was asked for", async () => {
    const scrolled = vi.fn<() => void>();
    HTMLElement.prototype.scrollIntoView = scrolled;
    const { container, all } = show("#/knowledge/documents/d1?quote=f0", { "GET /v1/knowledge/documents/d1": () => json(text({ unread: 2 })) }, { editor: false });
    await waitFor(() => expect(all(".knowledge-text .markdown h2")).toEqual(["Travel"]));
    expect(all(".document-quote")).toEqual(["Hotels cost 220 dollars.", "Breakfast is included."]);
    expect(container.querySelector(".document-quote")?.getAttribute("href")).toBe("#/knowledge/pages/p1");
    expect(scrolled).toHaveBeenCalledTimes(1);
    expect([all(".markdown ul > li"), all(".markdown th"), all(".markdown td")]).toEqual([["Trains.", "Buses."], ["Plan", "Price"], ["Pro", "29"]]);
    expect(container.querySelector(".markdown img, .markdown a:not(.document-quote)")).toBeNull();
    expect(screen.getByText(/The last 2 sentences are not shown/)).toBeTruthy();
    expect(screen.queryByRole("link", { name: "What it changes" })).toBeNull();
  });

  it("says when the sentence is gone, or the document is not theirs", async () => {
    show("#/knowledge/documents/d1?quote=f9", { "GET /v1/knowledge/documents/d1": () => json(text()) });
    expect(await screen.findByText(/no longer in this document/)).toBeTruthy();
    cleanup();
    show("#/knowledge/documents/d2", {}, { editor: false });
    expect(await screen.findByText(/does not exist, or is not yours/)).toBeTruthy();
  });

  it("shows one document's effect on every page, counting a contradiction between two pages once", async () => {
    const across = { ...change, page_id: "p1" };
    const pages = [{ page: travel, facts: [across, fact("f6", "Meals: 60 dollars.", { state: "accepted" })] }, { page: page("p2", "Flights"), facts: [across, fact("f7", "Seats: economy.")] }];
    const { all } = show("#/knowledge/documents/d1/changes", { "GET /v1/knowledge/documents/d1/changes": () => json({ document: { id: "d1", title: "march.pdf", status: "read" }, pages }) });
    await waitFor(() => expect(all(".changed-page")).toHaveLength(2));
    expect(all(".document-summary")).toEqual(["Touches 2 pages · 1 line changes or contradicts what is known · 1 new to review"]);
    expect(all(".changed-page")[0]).toContain("On the page: Meals: 60 dollars.");
  });
});

describe("the map", () => {
  const map = {
    can_edit: true,
    pages: [travel, page("p2", "Flights"), page("p3", "Parking", { gone: 1 })],
    links: [{ a: "p1", b: "p2", documents: ["travel.pdf"], conflicts: 0 }, { a: "p1", b: "p3", documents: [], conflicts: 2 }],
  };
  const routes = { "GET /v1/knowledge/map": () => json(map) };

  it("draws every page with its state in words, and opens around the one that is chosen", async () => {
    const { container } = show("#/knowledge/map", routes);
    await waitFor(() => expect(container.querySelectorAll(".map-page")).toHaveLength(3));
    expect(container.querySelectorAll("#knowledgeMap line")).toHaveLength(2);
    expect([...container.querySelectorAll(".map-page")].map((node) => [node.getAttribute("aria-label"), node.getAttribute("href")])).toEqual([
      ["Business travel: has a contradiction to settle", "#/knowledge/map?around=p1"],
      ["Flights: every line has its document", "#/knowledge/map?around=p2"],
      ["Parking: has a line its document no longer says", "#/knowledge/map?around=p3"],
    ]);
  });

  it("says in words what connects the page in the middle to the others", async () => {
    const { all, container } = show("#/knowledge/map?around=p1", routes);
    await waitFor(() => expect(all(".map-link")).toEqual(["Flights · both in travel.pdf", "Parking · 2 contradictions"]));
    expect(container.querySelector('.map-page[href="#/knowledge/pages/p1"]')).not.toBeNull();
  });
});

describe("a conversation's drafts", () => {
  const FIND = "POST /v1/knowledge/drafts";
  const KEEP = "POST /v1/knowledge/drafts/keep";

  it("reads nothing until asked, then keeps only what was picked, beside what it changes", async () => {
    const drafts = [draft("Hotels: 260 dollars.", { relation: "conflicts", other: old }), draft("Trains: second class."), draft("Meals: 60 dollars.", { relation: "same", other: fact("f2", "Meals: 60 dollars.") })];
    const { api, user, all } = show("#/knowledge/drafts/t1", { [FIND]: () => json({ drafts }), [KEEP]: () => json({ kept: 1 }) });
    const read = await screen.findByRole("button", { name: "Read the conversation" });
    expect(api.sent(FIND)).toEqual([]);
    await user.click(read);
    await waitFor(() => expect(all(".knowledge-found")).toHaveLength(3));
    expect(all(".knowledge-found")[0]).toContain("Contradicts: Hotels: 220 dollars.");
    expect(screen.getAllByRole<HTMLInputElement>("checkbox").map((box) => box.checked)).toEqual([true, true, false]);

    await user.click(screen.getByRole("checkbox", { name: "Trains: second class." }));
    await user.click(screen.getByRole("button", { name: "Send 1 to the review" }));
    expect(await screen.findByText(/1 statement waits for review/)).toBeTruthy();
    expect(api.sent(KEEP)[0]?.body).toEqual({ thread_id: "t1", drafts: [{ statement: "Hotels: 260 dollars.", quote: "We agreed: Hotels: 260 dollars.", page_title: "Business travel", relation: "conflicts", other_id: "f0" }] });
  });

  it("says why a conversation could not be read, and when it settled nothing", async () => {
    const { user } = show("#/knowledge/drafts/t1", { [FIND]: () => json({ detail: "The conversation is not settled yet." }, 409) });
    await user.click(await screen.findByRole("button", { name: "Read the conversation" }));
    expect((await screen.findByRole("alert")).textContent).toContain("not settled yet");
  });

  it("says so when it settled nothing", async () => {
    const { user } = show("#/knowledge/drafts/t2", { [FIND]: () => json({ drafts: [] }) });
    await user.click(await screen.findByRole("button", { name: "Read the conversation" }));
    expect(await screen.findByText(/settled nothing/)).toBeTruthy();
  });
});

describe("starting a page", () => {
  it("starts from the question the address carries and opens the page", async () => {
    const { api, user } = show("#/knowledge/new?question=Where%20can%20I%20park%3F", { "POST /v1/knowledge/pages": () => json(page("p8", "Parking")) });
    const topic = await screen.findByLabelText("Topic");
    await user.clear(topic);
    await user.type(topic, "Parking");
    await user.selectOptions(screen.getByLabelText(/Who reads it/), "Support Copilot");
    await user.click(screen.getByRole("button", { name: "Start the page" }));
    await waitFor(() => expect(window.location.hash).toBe("#/knowledge/pages/p8"));
    expect(api.sent("POST /v1/knowledge/pages")[0]?.body).toEqual({ title: "Parking", question: "Where can I park?", domains: ["support"] });
  });
});
