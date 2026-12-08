// Which notices this person has already looked at, kept in this browser per tenant and person (a notice is the tenant's, the "seen" is theirs).
// The highest id is enough: ids only grow, so anything above it arrived since.
import { localStore } from "@/shared/lib/storage";

const key = (tenant: string, principal: string) => `notices-seen:${tenant}:${principal}`;

export function lastSeen(tenant: string, principal: string): number {
  const value = Number(localStore.get(key(tenant, principal)));
  return Number.isFinite(value) ? value : 0;
}

export function markSeen(tenant: string, principal: string, id: number): void {
  if (id > lastSeen(tenant, principal)) localStore.set(key(tenant, principal), String(id));
}
