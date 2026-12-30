// The one set of line icons. A step's tier is shown by shape and named for a screen reader; colour carries nothing on its own.
import type { Tier } from "@/shared/api";

const PATHS = {
  read_only: "M11 4a7 7 0 1 0 0 14a7 7 0 0 0 0-14ZM20 20l-4-4",
  mutating: "M4 20h4L19 9l-4-4L4 16v4ZM13 7l4 4",
  outward: "M14 4h6v6M20 4l-8 8M18 14v6H4V6h6",
  unknown: "M12 10a2 2 0 1 0 0 4a2 2 0 0 0 0-4Z",
  lock: "M6 11h12v9H6v-9ZM8 11V8a4 4 0 0 1 8 0v3",
  thumbUp: "M7 10v10H4V10h3ZM7 10l4-7c1.6 0 2.6 1.2 2.3 2.8L12.7 9H18a2 2 0 0 1 2 2.4l-1.4 7a2 2 0 0 1-2 1.6H7",
  thumbDown: "M7 14V4H4v10h3ZM7 14l4 7c1.6 0 2.6-1.2 2.3-2.8L12.7 15H18a2 2 0 0 0 2-2.4l-1.4-7a2 2 0 0 0-2-1.6H7",
  // A robot's head: an antenna, two eyes and two ears.
  robot: "M12 8V4M6 8h12a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1V9a1 1 0 0 1 1-1ZM9.5 13v.5M14.5 13v.5M2 12v3M22 12v3",
  chat: "M5 5h14a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1h-7l-5 4v-4H5a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1Z",
  inbox: "M4 13l3-8h10l3 8v6H4v-6ZM4 13h5l1 2h4l1-2h5",
  bell: "M6 16V11a6 6 0 0 1 12 0v5l1.5 2h-15L6 16ZM10 21h4",
  ledger: "M6 3h12v18l-3-2-3 2-3-2-3 2V3ZM9 8h6M9 12h6",
  apps: "M4 4h6v6H4V4ZM14 4h6v6h-6V4ZM4 14h6v6H4v-6ZM17 14v6M14 17h6",
  plug: "M9 3v5M15 3v5M6 8h12v3a6 6 0 0 1-12 0V8ZM12 17v4",
  upload: "M12 16V4M7 9l5-5 5 5M4 16v4h16v-4",
  sun: "M12 8a4 4 0 1 0 0 8a4 4 0 0 0 0-8ZM12 2v2M12 20v2M2 12h2M20 12h2M5 5l1.4 1.4M17.6 17.6L19 19M5 19l1.4-1.4M17.6 6.4L19 5",
  moon: "M20 14A8 8 0 0 1 10 4a8 8 0 1 0 10 10Z",
  panel: "M4 5h16v14H4V5ZM10 5v14",
  menu: "M4 7h16M4 12h16M4 17h16",
  exit: "M10 4H5v16h5M14 8l4 4-4 4M18 12H9",
  plus: "M12 5v14M5 12h14",
  close: "M6 6l12 12M18 6L6 18",
  info: "M12 3a9 9 0 1 0 0 18a9 9 0 0 0 0-18ZM12 11v5M12 8v.01",
  back: "M14 6l-6 6l6 6",
  questions: "M4 6h2M10 6h10M4 12h2M10 12h10M4 18h2M10 18h6",
  // A question mark in a speech bubble.
  unanswered: "M5 4h14a1 1 0 0 1 1 1v11a1 1 0 0 1-1 1h-7l-5 4v-4H5a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1ZM10 8.5a2 2 0 1 1 2.6 1.9c-.4.1-.6.5-.6 1M12 14v.01",
  clip: "M20 11l-8.5 8.5a5 5 0 0 1-7-7L13 4a3.4 3.4 0 0 1 4.8 4.8L9.3 17.3a1.7 1.7 0 0 1-2.4-2.4L14.5 7",
  idea: "M9 18h6M10 21h4M8.5 15a6 6 0 1 1 7 0c-.6.5-.9 1.2-.9 2H9.4c0-.8-.3-1.5-.9-2Z",
} as const;

export type IconName = keyof typeof PATHS;

export const TIER_NAMES: Record<Tier, string> = { read_only: "Reads", mutating: "Changes data", outward: "Reaches outside" };

/** `label` names the shape for a screen reader; leave it empty where the words beside the icon already say it. */
export function Icon({ name, label, className = "size-3.5" }: { name: IconName; label: string; className?: string }) {
  return (
    <>
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" data-icon={name} className={`${className} shrink-0`}>
        <path d={PATHS[name]} />
      </svg>
      {label && <span className="sr-only">{label}: </span>}
    </>
  );
}
