import { useId, useState } from "react";
import type { AppTool } from "@/shared/api";
import { control, cx, label } from "@/shared/lib/classes";

/** A tool's kind in the page's words: what it does to the account, never the tier's code name. */
export const KIND: Record<AppTool["tier"], string> = { read_only: "Reads", mutating: "Changes", outward: "Sends" };

function ToolRow({ tool }: { tool: AppTool }) {
  const [open, setOpen] = useState(false);
  const panel = useId();
  return (
    <li className="tool-row border-b border-line last:border-b-0">
      <button
        type="button"
        aria-expanded={open}
        aria-controls={panel}
        className="flex w-full cursor-pointer items-center gap-2 px-3 py-2.5 text-left text-sm hover:bg-surface-hover focus-visible:outline-2 focus-visible:outline-accent"
        onClick={() => setOpen(!open)}
      >
        <span className="flex-1 font-medium">{tool.title}</span>
        <span className="tool-kind rounded-full bg-surface-hover px-2 text-[0.7rem] font-semibold text-ink-2">{KIND[tool.tier]}</span>
        <span aria-hidden className={cx("text-muted transition-transform motion-reduce:transition-none", open && "rotate-90")}>
          ›
        </span>
      </button>
      {open && (
        <div id={panel} className="tool-details flex flex-col gap-3 px-3 pb-3 text-sm">
          <div className="flex flex-col gap-1">
            <h4 className={label}>Description</h4>
            <p className="text-ink-2">{tool.description}</p>
          </div>
          <div className="flex flex-wrap gap-6">
            <div className="flex flex-col gap-1">
              <h4 className={label}>Tool ID</h4>
              <code className="tool-id font-mono text-xs text-muted">{tool.tool_id}</code>
            </div>
            <div className="flex flex-col gap-1">
              <h4 className={label}>Kind</h4>
              <span className="text-xs text-ink-2">
                {KIND[tool.tier]}
                {tool.asks_first && " · asks you first"}
              </span>
            </div>
          </div>
          {tool.arguments.length > 0 && (
            <div className="flex flex-col gap-1">
              <h4 className={label}>Arguments</h4>
              <ul className="flex flex-col gap-1">
                {tool.arguments.map((argument) => (
                  <li key={argument.name} className="tool-argument text-xs">
                    <code className="font-mono text-ink">{argument.name}</code> <span className="font-mono text-muted">{argument.type}</span>
                    {argument.required ? <span className="text-muted"> · required</span> : <span className="text-muted"> · optional</span>}
                    {argument.description && <span className="text-ink-2"> · {argument.description}</span>}
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}
    </li>
  );
}

/** Every tool the app gives the agent, searchable by title, description or id. */
export function ToolsList({ tools }: { tools: AppTool[] }) {
  const [search, setSearch] = useState("");
  const needle = search.trim().toLowerCase();
  const shown = needle
    ? tools.filter((tool) => [tool.title, tool.description, tool.tool_id].some((text) => text.toLowerCase().includes(needle)))
    : tools;
  return (
    <div className="flex flex-col gap-2">
      <div className="flex items-center gap-2">
        <h3 className={label}>Tools</h3>
        <span className="text-xs text-muted">{tools.length}</span>
        <input
          id="toolsSearch"
          type="search"
          aria-label="Search tools"
          placeholder="Search tools…"
          className={cx(control, "ml-auto w-52")}
          value={search}
          onChange={(event) => setSearch(event.target.value)}
        />
      </div>
      {shown.length === 0 ? (
        <p className="tools-empty text-sm text-muted">{tools.length === 0 ? "This app gives the agent no tools yet." : "No tool matches."}</p>
      ) : (
        <ul className="rounded-xl border border-line bg-surface">
          {shown.map((tool) => (
            <ToolRow key={tool.tool_id} tool={tool} />
          ))}
        </ul>
      )}
    </div>
  );
}
