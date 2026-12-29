import { useEffect, useSyncExternalStore } from "react";
import { create } from "zustand";
import { localStore } from "@/shared/lib/storage";

// How the page's sides are arranged. The two choices for a wide window are remembered in this browser; the drawer of a narrow one is not.
const FOLDED = "graph-agent-core:nav-folded";
const HIDDEN = "graph-agent-core:conversations-hidden";
/** Below this the navigation, the conversations and a comfortable line of text do not fit side by side, so the navigation starts folded. */
const ROOMY_PX = 1200;

interface Layout {
  /** The navigation shows its icons only. */
  folded: boolean;
  /** The conversation column is put away. */
  conversationsHidden: boolean;
  /** On a phone: the drawer that holds both is open. */
  drawer: boolean;
  toggleNav: () => void;
  toggleConversations: () => void;
  openDrawer: () => void;
  closeDrawer: () => void;
}

const stored = (key: string) => localStore.get(key);

export const useLayout = create<Layout>((set, get) => ({
  folded: stored(FOLDED) === null ? window.innerWidth < ROOMY_PX : stored(FOLDED) === "yes",
  conversationsHidden: stored(HIDDEN) === "yes",
  drawer: false,
  toggleNav() {
    const folded = !get().folded;
    localStore.set(FOLDED, folded ? "yes" : "no");
    set({ folded });
  },
  toggleConversations() {
    const conversationsHidden = !get().conversationsHidden;
    localStore.set(HIDDEN, conversationsHidden ? "yes" : "no");
    set({ conversationsHidden });
  },
  openDrawer: () => set({ drawer: true }),
  closeDrawer: () => set({ drawer: false }),
}));

const WIDE_WINDOW = "(width >= 700px)";
const onWidth = (notify: () => void) => {
  const wide = window.matchMedia?.(WIDE_WINDOW);
  wide?.addEventListener("change", notify);
  return () => wide?.removeEventListener("change", notify);
};
/** `desk:` for what is not only a matter of style: where a list is, beside what it opens or in its place. */
export const useWideWindow = (): boolean => useSyncExternalStore(onWidth, () => window.matchMedia?.(WIDE_WINDOW).matches ?? true);

/** While the drawer is open: Escape closes it, and so does a window that grew past a phone's width, which would otherwise leave the page behind it inert. */
export function useDrawerDismiss(): void {
  const open = useLayout((state) => state.drawer);
  const close = useLayout((state) => state.closeDrawer);
  useEffect(() => {
    if (!open) return undefined;
    const escape = (event: KeyboardEvent) => {
      if (event.key === "Escape") close();
    };
    const wide = window.matchMedia?.(WIDE_WINDOW);
    document.addEventListener("keydown", escape);
    wide?.addEventListener("change", close);
    return () => {
      document.removeEventListener("keydown", escape);
      wide?.removeEventListener("change", close);
    };
  }, [open, close]);
}
