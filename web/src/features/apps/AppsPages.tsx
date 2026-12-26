import { retryLine } from "@/shared/lib/classes";
import { AppDetailPage } from "./AppDetailPage";
import { AppsPage } from "./AppsPage";
import { ConnectedLanding } from "./ConnectedLanding";
import { useAppsRoute } from "./route";

/** The connected apps: the catalog, or one app's page, by the address's fragment. */
export function AppsPages({ ready, signedOut }: { ready: boolean; signedOut: boolean }) {
  const route = useAppsRoute();
  if (signedOut) {
    return (
      <section id="appsPage" className="relative flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto pb-6">
        <h2 className="text-base font-semibold">Apps</h2>
        <p className={retryLine}>Sign in to see the apps you can connect.</p>
      </section>
    );
  }
  if (route.page === "connected") return <ConnectedLanding outcome={route.outcome} enabled={ready} />;
  return route.page === "app" ? <AppDetailPage appId={route.appId} outcome={route.outcome} enabled={ready} /> : <AppsPage route={route} enabled={ready} />;
}
