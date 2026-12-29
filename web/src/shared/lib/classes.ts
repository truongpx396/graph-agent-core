export function cx(...classes: (string | false | null | undefined)[]): string {
  return classes.filter(Boolean).join(" ");
}

// The few control styles every feature shares, so they stay one look without a component library.
export const control =
  "rounded-lg border border-line bg-elevated px-2.5 py-1.5 text-sm text-ink placeholder:text-muted transition-colors enabled:hover:border-line-strong focus-visible:outline-2 focus-visible:outline-accent disabled:opacity-50";
export const button = `${control} cursor-pointer disabled:cursor-default enabled:hover:bg-surface-hover`;
export const chip = `${button} rounded-full text-xs`;
export const label = "text-xs font-semibold text-ink-2";
export const pageTitle = "text-xl font-semibold tracking-tight";
// A pop-up that opens above its button. On a phone it is a sheet along the bottom, since a box hung from a button there runs off the screen.
export const popover =
  "z-10 m-0 rounded-xl border border-line bg-elevated p-3 text-xs text-ink-2 shadow-card desk:absolute desk:bottom-full desk:mb-2 phone:fixed phone:inset-x-2 phone:top-auto phone:bottom-2 phone:w-auto";
export const pill =
  "flex cursor-pointer items-center gap-1.5 rounded-full border border-line px-2.5 py-1 text-xs text-ink-2 enabled:hover:bg-surface-hover focus-visible:outline-2 focus-visible:outline-accent disabled:cursor-default disabled:opacity-50 phone:min-h-9";
export const iconButton =
  "inline-flex size-9 shrink-0 cursor-pointer items-center justify-center rounded-lg text-ink-2 enabled:hover:bg-surface-hover focus-visible:outline-2 focus-visible:outline-accent disabled:cursor-default disabled:opacity-50 phone:size-11";
// A row of the navigation (app/SideNav.tsx). Folded to icons, its words stay for a screen reader; a phone never folds it.
export const navRow =
  "relative flex w-full cursor-pointer items-center gap-2.5 rounded-lg px-2.5 py-1.5 text-left text-sm text-ink-2 hover:bg-surface-hover focus-visible:outline-2 focus-visible:outline-accent aria-[current=page]:bg-accent-soft aria-[current=page]:font-semibold aria-[current=page]:text-ink desk:group-data-folded/nav:justify-center desk:group-data-folded/nav:px-0 phone:min-h-11";
export const navWords = "min-w-0 flex-1 truncate desk:group-data-folded/nav:sr-only";
// A data area's states (web/DESIGN.md): a shape while it loads, and a line that can retry when it could not.
export const skeleton = "animate-pulse rounded-lg bg-surface motion-reduce:animate-none";
export const retryLine = "load-failed px-2.5 py-1.5 text-xs text-ink-2";
