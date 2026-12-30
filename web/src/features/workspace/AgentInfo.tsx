// What the agent is for and every question to try with it, in one pop-up with two ways in: beside the agent's name, where a person looks for it, and beside the
// message box, since some questions only make sense in the middle of a conversation. The ids `agentInfo`, `tryAsking` and `suggestedQuestions` are what the tests find it by.
import { useCallback, useRef, useState } from "react";
import type { RuntimeAgent } from "@/shared/api";
import { cx, iconButton, label, pill, popover } from "@/shared/lib/classes";
import { useDismiss } from "@/shared/lib/useDismiss";
import { Icon } from "@/shared/ui/icons";
import { SUGGESTED_QUESTIONS } from "./domains";
import { Questions } from "./Questions";
import { useWorkspace } from "./store";

export interface AgentInfoProps {
  agent: RuntimeAgent | undefined;
  disabled: boolean;
  onAsk: (question: string) => void;
  /** `picker`: an icon beside the agent's name, opening down. `composer`: "Try asking", opening up. */
  at: "picker" | "composer";
}

export function AgentInfo({ agent, disabled, onAsk, at }: AgentInfoProps) {
  const domain = useWorkspace((state) => state.domain);
  const questions = SUGGESTED_QUESTIONS[domain] ?? [];
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const close = useCallback(() => setOpen(false), []);
  useDismiss(open, close, box);
  if (questions.length === 0 && !agent?.description) return null;
  return (
    <div ref={box} className="relative">
      {at === "picker" ? (
        <button type="button" id="agentInfo" className={iconButton} title="About this agent, and questions to try" aria-label="About this agent" aria-expanded={open} onClick={() => setOpen(!open)}>
          <Icon name="info" label="" className="size-4.5" />
        </button>
      ) : (
        <button type="button" id="tryAsking" className={pill} title="Questions to try with this agent" aria-expanded={open} onClick={() => setOpen(!open)}>
          <Icon name="idea" label="" />
          {/* The word gives way on a phone, where the row also holds the context ring. */}
          <span className="phone:sr-only">Try asking</span>
        </button>
      )}
      {open && (
        <dialog open aria-label="About this agent" className={cx(popover, "desk:right-auto desk:left-0 desk:w-md", at === "picker" && "desk:top-full desk:bottom-auto desk:mt-2 desk:mb-0")}>
          <div className="relative flex max-h-[min(60dvh,34rem)] flex-col gap-1.5 overflow-y-auto">
            {agent && <p className="text-sm font-semibold text-ink">{agent.display_name}</p>}
            {agent?.description && <p className="agent-description text-sm">{agent.description}</p>}
            {questions.length > 0 && (
              <>
                <p className={cx(label, "mt-2")} title="Tags say what a question is meant to exercise. A model tag applies when the router is on; a small model does not always follow the rest.">
                  Try asking
                </p>
                <div id="suggestedQuestions" className="flex flex-col gap-1.5">
                  <Questions
                    questions={questions}
                    disabled={disabled}
                    onAsk={(question) => {
                      close();
                      onAsk(question);
                    }}
                  />
                </div>
              </>
            )}
          </div>
        </dialog>
      )}
    </div>
  );
}
