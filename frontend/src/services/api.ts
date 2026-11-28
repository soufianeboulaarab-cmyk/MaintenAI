export type ApiStatus = "ready" | "database-unavailable" | "offline";

export async function readApiStatus(signal: AbortSignal): Promise<ApiStatus> {
  const response = await fetch("/api/ready", { signal, cache: "no-store" });
  if (response.status !== 200 && response.status !== 503) return "offline";
  const payload: unknown = await response.json();
  if (!payload || typeof payload !== "object" || !("service" in payload) || payload.service !== "backend") {
    return "offline";
  }
  return response.ok ? "ready" : "database-unavailable";
}
