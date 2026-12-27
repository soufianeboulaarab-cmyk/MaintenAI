import { submit } from "./auth";

export type RecordedStep = {
  prediction: { id: string; result: string; createdAt: string; simulationAlertId: string | null };
  alertChanged: boolean;
};

export async function recordSimulationStep(machineId: string, profile: "pump" | "machine-tool",
  input: Record<string, unknown>, signal: AbortSignal): Promise<RecordedStep> {
  const response = await submit(`/api/simulations/${machineId}/${profile}`, input, "POST", signal);
  return response.json();
}
