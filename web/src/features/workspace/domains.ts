import suggestions from "./suggestions.json";

// Example questions that exercise each domain's real tools. Which domains exist, and what each is for, comes from the runtime card.

/** An example question and what it is meant to exercise, so a person can check the agent against it. */
export interface Suggestion {
  text: string;
  /** The tier the router sends it to when the router is on; none means local. `make route-suggestions` checks every mark against the real classifier. */
  route?: "medium" | "strong";
  skill?: string;
  subagents?: string[];
  /** The tool calls the turn should need; a name twice means two calls. Left out where no call is expected, or the agent has a real choice. */
  tools?: string[];
}

// In suggestions.json so that tests/domains/test_suggested_questions.py can hold every skill, subagent and tool it names against the domains,
// and fail when a domain has one that no entry names.
// One entry per thing a domain can do, plus a few that exist to show routing. Each must make sense in a new conversation; the few that build on an
// earlier one (a ticket, an incident, a lead) come after the entry that creates it.
export const SUGGESTED_QUESTIONS = suggestions as Record<string, Suggestion[]>;
