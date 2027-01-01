import { describe, expect, it } from "vitest";
import { hashes, readRoute } from "./route";

describe("the address of a knowledge page", () => {
  it("reads back every address this feature writes", () => {
    expect(readRoute(hashes.pages)).toEqual({ at: "pages" });
    expect(readRoute(hashes.page("a1b2"))).toEqual({ at: "page", id: "a1b2", editing: false, line: null });
    expect(readRoute(hashes.page("a1b2", "f1"))).toEqual({ at: "page", id: "a1b2", editing: false, line: "f1" });
    expect(readRoute(hashes.edit("a1b2"))).toEqual({ at: "page", id: "a1b2", editing: true, line: null });
    expect(readRoute(hashes.document("d1"))).toEqual({ at: "document", id: "d1", quote: null });
    expect(readRoute(hashes.document("d1", "f1"))).toEqual({ at: "document", id: "d1", quote: "f1" });
    expect(readRoute(hashes.review)).toEqual({ at: "review" });
    expect(readRoute(hashes.documents)).toEqual({ at: "documents" });
    expect(readRoute(hashes.changes("d1"))).toEqual({ at: "changes", id: "d1" });
    expect(readRoute(hashes.map)).toEqual({ at: "map", around: null });
    expect(readRoute(hashes.around("p1"))).toEqual({ at: "map", around: "p1" });
    expect(readRoute(hashes.drafts("sysrun:a/b"))).toEqual({ at: "drafts", threadId: "sysrun:a/b" });
    expect(readRoute(`${hashes.new}?title=Parking&question=Where%20can%20I%20park%3F`)).toEqual({ at: "new", title: "Parking", question: "Where can I park?" });
  });

  it("takes no id the server could not have made, since it goes into a request", () => {
    for (const hash of ["#/knowledge/pages/..%2F..%2Fchat", "#/knowledge/pages/", "#/knowledge/nowhere", "#/knowledge/drafts/%E0%A4%A"]) expect(readRoute(hash)).toEqual({ at: "pages" });
    expect(readRoute("#/knowledge/map?around=a%20b%3Cscript")).toEqual({ at: "map", around: null });
  });
});
