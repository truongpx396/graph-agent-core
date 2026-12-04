import { apiFetch, apiJson, type Connector, type ConnectorChange, type ConnectorDraft, type ConnectorList, type ConnectorTest, errorFrom } from "@/shared/api";

const path = (id: string) => `/v1/connectors/${encodeURIComponent(id)}` as const;

export const listConnectors = () => apiJson<ConnectorList>("/v1/connectors");
export const createConnector = (draft: ConnectorDraft) => apiJson<Connector>("/v1/connectors", { method: "POST", json: draft });
export const updateConnector = (id: string, change: ConnectorChange) => apiJson<Connector>(path(id), { method: "PUT", json: change });
export const testConnector = (id: string) => apiJson<ConnectorTest>(`${path(id)}/test`, { method: "POST" });

export async function deleteConnector(id: string): Promise<void> {
  const response = await apiFetch(path(id), { method: "DELETE" });
  if (!response.ok) throw await errorFrom(response);
}
