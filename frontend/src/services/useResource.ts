import { useEffect, useState } from "react";
import { apiFetch } from "./auth";

async function read<T>(path: string, signal: AbortSignal): Promise<T> {
  const response = await apiFetch(path, { signal });
  if (response.status === 404) throw new Error("Équipement introuvable.");
  if (!response.ok) throw new Error("Les données sont momentanément indisponibles.");
  return response.json();
}

export function useResource<T>(path: string) {
  const [data, setData] = useState<T>();
  const [error, setError] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    read<T>(path, controller.signal).then(setData).catch((failure) => {
      if (!controller.signal.aborted) setError(failure.message);
    });
    return () => controller.abort();
  }, [path]);
  return { data, setData, error };
}

