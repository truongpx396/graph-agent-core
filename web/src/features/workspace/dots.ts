const DOTS = ["bg-workspace-1", "bg-workspace-2", "bg-workspace-3", "bg-workspace-4"];

/** A domain's dot, by its place in the card's list. Decoration beside a name, never the only sign. */
export const workspaceDot = (index: number) => (index < 0 ? "bg-line-strong" : (DOTS[index % DOTS.length] ?? "bg-line-strong"));
