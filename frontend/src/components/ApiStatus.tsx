import { useEffect, useState } from "react";
import { readApiStatus, type ApiStatus as Status } from "../services/api";

const labels = {
  loading: "Vérification en cours…",
  ready: "API et base disponibles",
  "database-unavailable": "Base indisponible",
  offline: "API inaccessible",
};

export function ApiStatus() {
  const [status, setStatus] = useState<Status | "loading">("loading");
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      controller.abort();
      setStatus("offline");
    }, 5000);
    void readApiStatus(controller.signal)
      .then((result) => { if (!controller.signal.aborted) setStatus(result); })
      .catch(() => { if (!controller.signal.aborted) setStatus("offline"); })
      .finally(() => window.clearTimeout(timer));
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [attempt]);

  return (
    <div className="api-status">
      <span role="status" className={status === "ready" ? "available" : ""}>{labels[status]}</span>
      <button type="button" disabled={status === "loading"} onClick={() => {
        setStatus("loading");
        setAttempt((value) => value + 1);
      }}>Actualiser</button>
    </div>
  );
}
