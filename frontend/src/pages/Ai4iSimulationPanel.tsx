import { useEffect, useId, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { apiFetch } from "../services/auth";
import { recordSimulationStep } from "../services/simulation";
import { createAi4iSimulator } from "../services/simulateAi4i";
import type { Ai4iObservation } from "../services/simulateAi4i";
import { createMachineToolScenario } from "../services/machineToolScenario";
import type { ReplayCut, SpindleCut, VibrationReplay } from "../services/machineToolScenario";

const MODEL_VERSION = "ai4i-random-forest-v2";
const MODEL_THRESHOLD = 0.21;
const INTERVAL_MS = 2000;
const emptyModelCounts = { detected: 0, missed: 0, falseAlerts: 0, wearDetected: 0 };
const emptyCounts = { total: 0, anomalies: 0, paired: 0, wearFailures: 0,
  v2All: emptyModelCounts, v2: emptyModelCounts, candidate: emptyModelCounts };

type NextScenario = ReturnType<typeof createMachineToolScenario>;
type ToolSimulator = ReturnType<typeof createAi4iSimulator>;
type Run = {
  id: string; step: number; controller: AbortController; stopping: boolean; timer?: number;
  simulate: ToolSimulator; previous?: ObservationResult;
};
type ThermalResult = { expectedGapC: number; residualC: number; thresholdC: number; exceedsThreshold: boolean };
type ObservationResult = {
  id: string; step: number; createdAt: string; observation: Ai4iObservation; simulatedFailure: boolean;
  toolWearFailure: boolean; toolReplaced: boolean;
  failureClass: 0 | 1; failureScore: number;
  thermal: ThermalResult | null; thermalAlert: boolean; thermalDriftC: number;
  chatter: ReplayCut | null; spindle: SpindleCut | null;
  wearCandidate: { immediate: boolean; rescuedByPhysicalRule?: boolean } | null;
  finalizedWear?: { step: number; alert: boolean; rescuedAtReset: boolean; alertId?: string };
};
type FailureResult = Pick<ObservationResult, "failureClass" | "failureScore" | "thermal" | "thermalAlert"
  | "chatter" | "spindle" | "wearCandidate"> & { wearPreviousDecision: ObservationResult["finalizedWear"] | null };
type BaselineStatus = { ready: boolean; evaluation: { modelVersion: string; threshold: number } | null };

function detectedAnomalyTypes(thermal: boolean, chatter: ReplayCut | null, spindle: SpindleCut | null) {
  return [
    thermal && "Dérive thermique",
    chatter?.alert && "Broutement",
    spindle?.alert && "Vibration anormale de la broche",
  ].filter(Boolean);
}

function scoreDecision(counts: typeof emptyModelCounts, observation: ObservationResult, alert: boolean) {
  return {
    detected: counts.detected + Number(observation.simulatedFailure && alert),
    missed: counts.missed + Number(observation.simulatedFailure && !alert),
    falseAlerts: counts.falseAlerts + Number(!observation.simulatedFailure && alert),
    wearDetected: counts.wearDetected + Number(observation.toolWearFailure && alert),
  };
}

function wearDecision(entry: ObservationResult) {
  if (entry.wearCandidate?.rescuedByPhysicalRule) return "Panne confirmée · puissance ou surcharge";
  if (entry.finalizedWear) {
    if (entry.finalizedWear.rescuedAtReset) return "Signalée à la remise à zéro";
    return entry.finalizedWear.alert ? "Panne signalée" : "Aucune panne signalée";
  }
  if (!entry.wearCandidate) return "Indisponible";
  return entry.wearCandidate.immediate ? "Panne signalée immédiatement" : "En attente de la mesure suivante";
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

export function Ai4iSimulationPanel({ equipmentLabel, machineId, onAlert }: {
  equipmentLabel: string; machineId: string; onAlert: () => void;
}) {
  const titleId = useId();
  const [status, setStatus] = useState<"idle" | "running" | "stopping">("idle");
  const [counts, setCounts] = useState(emptyCounts);
  const [recent, setRecent] = useState<ObservationResult[]>([]);
  const [error, setError] = useState("");
  const [replayUnavailable, setReplayUnavailable] = useState(false);
  const [lastAlert, setLastAlert] = useState<string | null>(null);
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
    const sample = run.simulate(thermalDriftC);
    try {
      const { prediction, alertChanged } = await recordSimulationStep(machineId, "machine-tool", {
        runId: run.id, step: run.step, observation: sample.observation,
        chatter: chatter && { session: chatter.session, seconds: chatter.seconds },
        spindle: spindle && { session: spindle.session, seconds: spindle.seconds },
      }, run.controller.signal);
      const result = JSON.parse(prediction.result) as FailureResult;
      if (run.controller.signal.aborted || active.current !== run) return;
      const finalized = result.wearPreviousDecision;
      const prior = run.previous;
      const scored = finalized && prior?.step === finalized.step ? prior : undefined;
      const entry: ObservationResult = {
        ...sample, id: prediction.id, step: run.step, createdAt: prediction.createdAt,
        ...result, thermalDriftC,
      };
      run.previous = entry;
      run.step += 1;
      const alertId = prediction.simulationAlertId ?? finalized?.alertId;
      if (alertId) setLastAlert(alertId);
      if (alertChanged) onAlert();
      setRecent((previous) => [entry, ...previous.map((row) =>
        finalized && row.step === finalized.step ? { ...row, finalizedWear: finalized } : row)].slice(0, 8));
      setCounts((previous) => ({
        total: previous.total + 1,
        anomalies: previous.anomalies + Number(detectedAnomalyTypes(result.thermalAlert, result.chatter, result.spindle).length > 0),
        paired: previous.paired + Number(!!scored),
        wearFailures: previous.wearFailures + Number(scored?.toolWearFailure ?? false),
        v2All: scoreDecision(previous.v2All, entry, entry.failureClass === 1),
        v2: scored ? scoreDecision(previous.v2, scored, scored.failureClass === 1) : previous.v2,
        candidate: scored && finalized ? scoreDecision(previous.candidate, scored, finalized.alert) : previous.candidate,
      }));
      if (run.stopping) finish(run);
      else run.timer = window.setTimeout(() => void sendObservation(run, nextScenario), INTERVAL_MS);
    } catch (failure) {
      fail(run, failure);
    }
  }

  async function start() {
    if (active.current) return;
    const run: Run = { id: crypto.randomUUID(), step: 0, controller: new AbortController(),
      stopping: false, simulate: createAi4iSimulator() };
    active.current = run;
    setStatus("running");
    setError("");
    setReplayUnavailable(false);
    setLastAlert(null);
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
    <p>La V2 et le détecteur différé avec contrôle de puissance et de surcharge évaluent les mêmes coupes simulées.</p>
    <p>Le flux continue jusqu’à l’arrêt. Les dérives simulées démarrent à des moments aléatoires. Les décisions de broutement et de vibration proviennent de sessions de fraisage Hurco rejouées dans un ordre aléatoire.</p>
    <p>L’usure augmente à chaque coupe, puis repart à zéro au changement d’outil. Le détecteur différé déclenche les alertes de panne. Les règles d’anomalie peuvent aussi déclencher une alerte de suivi.</p>
    {lastAlert && <p><Link to={`/alertes?alerte=${lastAlert}`}>Consulter la dernière alerte</Link></p>}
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
        <div><dt>Anomalies</dt><dd>{counts.anomalies}</dd>
          <dd className="anomaly-types">{types.length ? types.join(" · ") : "Aucune alerte confirmée sur la dernière observation"}</dd></div>
      </dl>
      {latest && !latest.wearCandidate && <p role="status">Détecteur d’usure différé indisponible.</p>}
      {counts.paired === 0 && <p>V2 · {counts.v2All.detected} détectées, {counts.v2All.missed} ratées,
        {" "}{counts.v2All.falseAlerts} fausses alertes.</p>}
      {counts.paired > 0 && <div className="table-scroll"><table>
        <caption>Comparaison sur {counts.paired} coupes évaluées par les deux détecteurs</caption>
        <thead><tr><th scope="col">Modèle</th><th scope="col">Pannes détectées</th><th scope="col">Pannes manquées</th>
          <th scope="col">Fausses alertes</th><th scope="col">Pannes d’usure détectées</th></tr></thead>
        <tbody>{(["v2", "candidate"] as const).map((key) => <tr key={key}>
          <th scope="row">{key === "v2" ? "V2 actuelle" : "Différé + puissance et surcharge"}</th>
          <td>{counts[key].detected}</td><td>{counts[key].missed}</td><td>{counts[key].falseAlerts}</td>
          <td>{counts[key].wearDetected} / {counts.wearFailures}</td>
        </tr>)}</tbody>
      </table></div>}
      {last && <p>Dernière observation : {last.airTemperatureC.toLocaleString("fr")} °C air · {last.processTemperatureC.toLocaleString("fr")} °C procédé
        {" · "}{last.rotationalSpeedRpm} tr/min · {last.torqueNm.toLocaleString("fr")} N·m · {last.toolWearMin} min d’usure</p>}
      {latest?.thermal && <p>Écart procédé–air attendu {latest.thermal.expectedGapC.toLocaleString("fr", { maximumFractionDigits: 2 })} °C ·
        seuil ±{latest.thermal.thresholdC.toLocaleString("fr", { maximumFractionDigits: 2 })} °C · confirmation sur deux mesures</p>}
      <div className="table-scroll"><table>
        <thead><tr><th scope="col">Heure</th><th scope="col">Produit</th><th scope="col">Usure de l’outil</th>
          <th scope="col">État simulé</th><th scope="col">Prédiction V2</th><th scope="col">Détecteur différé</th>
          <th scope="col">Anomalie</th></tr></thead>
        <tbody>{recent.map((entry) => <tr key={entry.id}>
          <td>{new Date(entry.createdAt).toLocaleTimeString("fr")}</td>
          <td>{entry.observation.productType}</td>
          <td>{entry.observation.toolWearMin} min{entry.toolReplaced ? " · Outil remplacé" : ""}</td>
          <td>{entry.toolWearFailure ? "Panne d’usure" : entry.simulatedFailure ? "Panne" : "Sain"}</td>
          <td>{entry.failureClass === 1 ? "Panne signalée" : "Aucune panne signalée"} · {entry.failureScore.toLocaleString("fr", { maximumFractionDigits: 4 })}</td>
          <td>{wearDecision(entry)}</td>
          <td title={entry.chatter && entry.spindle
            ? `Broutement · ${entry.chatter.session} à ${entry.chatter.seconds} s\nVibration · ${entry.spindle.session} à ${entry.spindle.seconds} s`
            : undefined}><AnomalySummary entry={entry} /></td>
        </tr>)}</tbody>
      </table></div>
    </>}
  </section>;
}
