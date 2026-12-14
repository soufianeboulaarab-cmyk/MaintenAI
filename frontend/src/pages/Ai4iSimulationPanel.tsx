import { useEffect, useId, useRef, useState } from "react";
import { apiFetch, submit } from "../services/auth";
import { simulateAi4i } from "../services/simulateAi4i";
import type { Ai4iObservation } from "../services/simulateAi4i";
import { createMachineToolScenario } from "../services/machineToolScenario";
import type { ReplayCut, SpindleCut, VibrationReplay } from "../services/machineToolScenario";

const MODEL_VERSION = "ai4i-random-forest-v2";
const MODEL_THRESHOLD = 0.21;
const INTERVAL_MS = 2000;
const emptyCounts = { total: 0, detected: 0, missed: 0, falseAlerts: 0, anomalies: 0 };

type NextScenario = ReturnType<typeof createMachineToolScenario>;
type Run = {
  controller: AbortController; stopping: boolean; previousOutlier: boolean; timer?: number;
};
type ThermalResult = { expectedGapC: number; residualC: number; thresholdC: number; exceedsThreshold: boolean };
type ObservationResult = {
  id: string; createdAt: string; observation: Ai4iObservation; simulatedFailure: boolean;
  failureClass: 0 | 1; failureScore: number;
  thermal: ThermalResult | null; thermalAlert: boolean; thermalDriftC: number;
  chatter: ReplayCut | null; spindle: SpindleCut | null;
};
type PersistedPrediction = { id: string; modelVersion: string; result: string; createdAt: string };
type FailureResult = { failureClass: 0 | 1; failureScore: number; decisionThreshold: number };
type BaselineStatus = { ready: boolean; evaluation: { modelVersion: string; threshold: number } | null };

function detectedAnomalyTypes(thermal: boolean, chatter: ReplayCut | null, spindle: SpindleCut | null) {
  return [
    thermal && "Dérive thermique",
    chatter?.alert && "Broutement",
    spindle?.alert && "Vibration anormale de la broche",
  ].filter(Boolean);
}

function AnomalySummary({ entry }: { entry: ObservationResult }) {
  const details: string[] = [];
  if (entry.thermal?.exceedsThreshold) {
    const residual = entry.thermal.residualC.toLocaleString("fr", { maximumFractionDigits: 2, signDisplay: "always" });
    const state = entry.thermalAlert ? "" : " · à confirmer";
    details.push(`Dérive thermique (${residual} °C${state})`);
  }
  if (entry.chatter?.alert) {
    const score = entry.chatter.score.toLocaleString("fr", { style: "percent", maximumFractionDigits: 0 });
    details.push(`Broutement (${score})`);
  }
  if (entry.spindle?.alert) {
    const velocity = entry.spindle.velocityMmS.toLocaleString("fr", { maximumFractionDigits: 3 });
    details.push(`Vibration anormale de la broche (${velocity} mm/s RMS)`);
  }
  const unavailable = [
    !entry.thermal && "thermique",
    !entry.chatter && "broutement",
    !entry.spindle && "vibration de broche",
  ].filter(Boolean);
  if (unavailable.length) details.push(`Détection indisponible (${unavailable.join(", ")})`);
  if (!details.length) details.push("Aucune anomalie détectée");
  if (entry.thermalDriftC) {
    const drift = entry.thermalDriftC.toLocaleString("fr", { signDisplay: "always" });
    details.push(`Dérive injectée (${drift} °C)`);
  }
  return details.map((description) => <div key={description}>{description}</div>);
}

export function Ai4iSimulationPanel({ equipmentLabel, machineId }: { equipmentLabel: string; machineId: string }) {
  const titleId = useId();
  const [status, setStatus] = useState<"idle" | "running" | "stopping">("idle");
  const [counts, setCounts] = useState(emptyCounts);
  const [recent, setRecent] = useState<ObservationResult[]>([]);
  const [error, setError] = useState("");
  const [replayUnavailable, setReplayUnavailable] = useState(false);
  const active = useRef<Run | null>(null);

  useEffect(() => () => {
    const run = active.current;
    if (run) {
      window.clearTimeout(run.timer);
      run.controller.abort();
      active.current = null;
    }
  }, []);

  function finish(run: Run) {
    if (active.current === run) {
      active.current = null;
      setStatus("idle");
    }
  }

  function fail(run: Run, failure: unknown) {
    if (run.controller.signal.aborted || active.current !== run) return;
    setError(failure instanceof Error ? failure.message : "La simulation a été interrompue.");
    finish(run);
  }

  async function sendObservation(run: Run, nextScenario: NextScenario) {
    run.timer = undefined;
    if (run.stopping || run.controller.signal.aborted) {
      finish(run);
      return;
    }
    const { thermalDriftC, chatter, spindle } = nextScenario();
    const sample = simulateAi4i(Math.random, thermalDriftC);
    try {
      const payload = { machineId, kind: "FAILURE", ai4i: sample.observation };
      const [prediction, thermal] = await Promise.all([
        submit("/api/predictions/run", payload, "POST", run.controller.signal)
          .then((response) => response.json() as Promise<PersistedPrediction>),
        submit("/api/simulations/machine-tool/anomaly", sample.observation, "POST", run.controller.signal)
          .then((response) => response.json() as Promise<ThermalResult>)
          .catch(() => null),
      ]);
      const result = JSON.parse(prediction.result) as FailureResult;
      if (run.controller.signal.aborted || active.current !== run) return;
      if (prediction.modelVersion !== MODEL_VERSION || result.decisionThreshold !== MODEL_THRESHOLD) {
        throw new Error("La version ou le seuil du modèle a changé. Simulation arrêtée.");
      }
      const outlier = thermal?.exceedsThreshold ?? false;
      const thermalAlert = run.previousOutlier && outlier;
      run.previousOutlier = outlier;
      setRecent((previous) => [{
        ...sample, id: prediction.id, createdAt: prediction.createdAt,
        failureClass: result.failureClass, failureScore: result.failureScore,
        thermal, thermalAlert, thermalDriftC, chatter, spindle,
      }, ...previous].slice(0, 8));
      setCounts((previous) => ({
        total: previous.total + 1,
        detected: previous.detected + Number(sample.simulatedFailure && result.failureClass === 1),
        missed: previous.missed + Number(sample.simulatedFailure && result.failureClass === 0),
        falseAlerts: previous.falseAlerts + Number(!sample.simulatedFailure && result.failureClass === 1),
        anomalies: previous.anomalies + Number(detectedAnomalyTypes(thermalAlert, chatter, spindle).length > 0),
      }));
      if (run.stopping) finish(run);
      else run.timer = window.setTimeout(() => void sendObservation(run, nextScenario), INTERVAL_MS);
    } catch (failure) {
      fail(run, failure);
    }
  }

  async function start() {
    if (active.current) return;
    const run: Run = { controller: new AbortController(), stopping: false, previousOutlier: false };
    active.current = run;
    setStatus("running");
    setError("");
    setReplayUnavailable(false);
    setCounts(emptyCounts);
    setRecent([]);
    try {
      const [response, replay] = await Promise.all([
        apiFetch("/api/predictions/baseline", { signal: run.controller.signal }),
        fetch(`${import.meta.env.BASE_URL}cnc-vibration-replay.json`, { signal: run.controller.signal })
          .then(async (asset) => {
            if (!asset.ok) return null;
            const data: VibrationReplay = await asset.json();
            return data.chatter?.length && data.spindle?.length ? data : null;
          }).catch(() => null),
      ]);
      if (active.current !== run) return;
      setReplayUnavailable(replay === null);
      if (!response.ok) throw new Error("Impossible de vérifier le modèle AI4I.");
      const model: BaselineStatus = await response.json();
      if (!model.ready || model.evaluation?.modelVersion !== MODEL_VERSION
        || model.evaluation.threshold !== MODEL_THRESHOLD) {
        throw new Error("La Random Forest V2 au seuil de 0,21 est indisponible. Vérifie le montage Docker AI4I.");
      }
      await sendObservation(run, createMachineToolScenario(replay));
    } catch (failure) {
      fail(run, failure);
    }
  }

  function stop() {
    const run = active.current;
    if (!run) return;
    run.stopping = true;
    if (run.timer === undefined) setStatus("stopping");
    else {
      window.clearTimeout(run.timer);
      finish(run);
    }
  }

  const latest = recent[0];
  const last = latest?.observation;
  const types = latest ? detectedAnomalyTypes(latest.thermalAlert, latest.chatter, latest.spindle) : [];
  return <section className="panel ai4i-simulation" aria-labelledby={titleId}>
    <h2 id={titleId}>Simulation · {equipmentLabel}</h2>
    <p>Détection de pannes avec la Random Forest V2 sur un profil d’usinage synthétique AI4I commun aux machines-outils.</p>
    <p>Le flux continue jusqu’à l’arrêt. Les dérives simulées démarrent à des moments aléatoires. Les décisions de broutement et de vibration proviennent de sessions de fraisage Hurco rejouées dans un ordre aléatoire.</p>
    <p>Les prédictions V2 sont enregistrées dans Analyse.</p>
    {error && <p role="alert">{error}</p>}
    <div className="account-form">
      {status === "idle" ? <button type="button" onClick={() => void start()}>Lancer la simulation</button>
        : <button type="button" disabled={status === "stopping"} onClick={stop}>
          {status === "stopping" ? "Arrêt en cours…" : "Arrêter la simulation"}
        </button>}
    </div>
    <p role="status">{status === "idle" ? "Flux arrêté" : status === "running" ? "Flux en cours" : "Fin de l’envoi en cours"}</p>
    {replayUnavailable && <p role="status">Rejeu de broutement et de vibration indisponible.</p>}
    {counts.total > 0 && <>
      <dl className="simulation-counts">
        <div><dt>Observations</dt><dd>{counts.total}</dd></div>
        <div><dt>Pannes détectées</dt><dd>{counts.detected}</dd></div>
        <div><dt>Pannes manquées</dt><dd>{counts.missed}</dd></div>
        <div><dt>Fausses alertes V2</dt><dd>{counts.falseAlerts}</dd></div>
        <div><dt>Anomalies</dt><dd>{counts.anomalies}</dd>
          <dd className="anomaly-types">{types.length ? types.join(" · ") : "Aucune alerte confirmée sur la dernière observation"}</dd></div>
      </dl>
      {last && <p>Dernière observation : {last.airTemperatureC.toLocaleString("fr")} °C air · {last.processTemperatureC.toLocaleString("fr")} °C procédé
        {" · "}{last.rotationalSpeedRpm} tr/min · {last.torqueNm.toLocaleString("fr")} N·m · {last.toolWearMin} min d’usure</p>}
      {latest?.thermal && <p>Écart procédé–air attendu {latest.thermal.expectedGapC.toLocaleString("fr", { maximumFractionDigits: 2 })} °C ·
        seuil ±{latest.thermal.thresholdC.toLocaleString("fr", { maximumFractionDigits: 2 })} °C · confirmation sur deux mesures</p>}
      <div className="table-scroll"><table>
        <thead><tr><th scope="col">Heure</th><th scope="col">Produit</th><th scope="col">État simulé</th><th scope="col">Prédiction V2</th>
          <th scope="col">Score V2</th><th scope="col">Anomalie</th></tr></thead>
        <tbody>{recent.map((entry) => <tr key={entry.id}>
          <td>{new Date(entry.createdAt).toLocaleTimeString("fr")}</td>
          <td>{entry.observation.productType}</td>
          <td>{entry.simulatedFailure ? "Panne" : "Sain"}</td>
          <td>{entry.failureClass === 1 ? "Panne signalée" : "Aucune panne signalée"}</td>
          <td>{entry.failureScore.toLocaleString("fr", { maximumFractionDigits: 4 })}</td>
          <td title={entry.chatter && entry.spindle
            ? `Broutement · ${entry.chatter.session} à ${entry.chatter.seconds} s\nVibration · ${entry.spindle.session} à ${entry.spindle.seconds} s`
            : undefined}><AnomalySummary entry={entry} /></td>
        </tr>)}</tbody>
      </table></div>
    </>}
  </section>;
}
