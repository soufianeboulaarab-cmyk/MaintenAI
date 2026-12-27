import { useEffect, useId, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { recordSimulationStep } from "../services/simulation";

const conditions = {
  healthy: "Sain",
  unbalance: "Déséquilibre",
  cavitation: "Cavitation",
};

const phases = {
  reference: "Référence saine",
  normal: "Fonctionnement normal",
  valve: "Fermeture de vanne",
  recovery: "Retour à la normale",
  unbalance: "Déséquilibre du rotor",
  cavitation: "Cavitation à l’aspiration",
};

const anomalyLabels = {
  LOW_FLOW: "Baisse de débit",
  HIGH_FLOW: "Hausse de débit",
  HIGH_VIBRATION: "Hausse des vibrations",
};
const historyLimit = 200;

type Observation = {
  sequence: number;
  cycle: number;
  elapsedSeconds: number;
  phase: keyof typeof phases;
  referenceCondition: keyof typeof conditions;
  sourceCase: string;
  flowLMin: number;
  vibrationCh4G: number;
  vibrationCh5G: number;
  prediction: { condition: keyof typeof conditions; score: number; modelVersion: string };
  anomaly: { referenceReady: boolean; types: (keyof typeof anomalyLabels)[] };
};

type Run = { id: string; controller: AbortController; timer?: number };

function ruleStatus(anomaly: Observation["anomaly"]) {
  if (!anomaly.referenceReady) return "Acquisition de la référence";
  return anomaly.types.length ? anomaly.types.map((type) => anomalyLabels[type]).join(" + ") : "Aucune";
}

const decimal = new Intl.NumberFormat("fr", { maximumFractionDigits: 3 });
const percent = new Intl.NumberFormat("fr", { style: "percent", maximumFractionDigits: 0 });

export function PumpSimulationPanel({ equipmentLabel, machineId, onAlert }: {
  equipmentLabel: string; machineId: string; onAlert: () => void;
}) {
  const titleId = useId();
  const active = useRef<Run | null>(null);
  const [rows, setRows] = useState<Observation[]>([]);
  const [anomalyCount, setAnomalyCount] = useState(0);
  const [lastAlert, setLastAlert] = useState<string | null>(null);
  const [status, setStatus] = useState<"idle" | "running" | "stopped">("idle");
  const [interval, setIntervalMs] = useState(400);
  const [error, setError] = useState("");

  useEffect(() => () => {
    if (active.current) {
      active.current.controller.abort();
      window.clearTimeout(active.current.timer);
      active.current = null;
    }
  }, []);

  async function advance(run: Run, sequence: number, delay: number) {
    try {
      const { prediction, alertChanged } = await recordSimulationStep(machineId, "pump",
        { runId: run.id, step: sequence }, run.controller.signal);
      const row = JSON.parse(prediction.result) as Observation;
      if (active.current !== run) return;
      if (row.sequence !== sequence) throw new Error("Le flux de la pompe est désynchronisé.");
      setRows((previous) => [...previous.slice(-(historyLimit - 1)), row]);
      if (row.anomaly.types.length) setAnomalyCount((previous) => previous + 1);
      if (prediction.simulationAlertId) setLastAlert(prediction.simulationAlertId);
      if (alertChanged) onAlert();
      run.timer = window.setTimeout(() => void advance(run, sequence + 1, delay), delay);
    } catch (failure) {
      if (active.current !== run) return;
      active.current = null;
      setError(failure instanceof Error ? failure.message : "La simulation a été interrompue.");
      setStatus("stopped");
    }
  }

  function start() {
    if (active.current) return;
    const run = { id: crypto.randomUUID(), controller: new AbortController() };
    active.current = run;
    setRows([]);
    setAnomalyCount(0);
    setLastAlert(null);
    setError("");
    setStatus("running");
    void advance(run, 0, interval);
  }

  function stop() {
    const run = active.current;
    if (!run) return;
    active.current = null;
    window.clearTimeout(run.timer);
    run.controller.abort();
    setStatus("stopped");
  }

  const last = rows.at(-1);
  const running = status === "running";
  return <section className="panel ai4i-simulation pump-simulation" aria-labelledby={titleId}>
    <h2 id={titleId}>Simulation · {equipmentLabel}</h2>
    <p>Le débit est simulé et les vibrations proviennent des essais réservés Motor 4. Les scénarios se répètent jusqu’à l’arrêt.</p>
    <div className="pump-controls">
      <label>Cadence de la simulation <select value={interval} disabled={running}
        onChange={(event) => setIntervalMs(Number(event.target.value))}>
        <option value={400}>Accélérée</option>
        <option value={2000}>Une mesure toutes les 2 secondes</option>
      </select></label>
      {running ? <button type="button" onClick={stop}>Arrêter la simulation</button>
        : <button type="button" onClick={start}>Lancer la simulation de la pompe</button>}
    </div>
    {error && <p role="alert">{error}</p>}
    {lastAlert && <p><Link to={`/alertes?alerte=${lastAlert}`}>Consulter la dernière alerte</Link></p>}
    <p role="status">{running ? "Simulation en cours"
      : status === "stopped" ? "Simulation arrêtée" : "Simulation prête à démarrer"}</p>
    {last && <>
      <dl className="simulation-counts">
        <div><dt>Observation</dt><dd>{last.sequence + 1}</dd></div>
        {last.cycle > 0 && <div><dt>Cycle</dt><dd>{last.cycle}</dd></div>}
        <div><dt>Phase</dt><dd>{phases[last.phase]}</dd></div>
        <div><dt>Défaut Motor 4</dt><dd>{conditions[last.prediction.condition]}</dd></div>
        <div><dt>Anomalies</dt><dd>{anomalyCount}</dd>
          <dd className="anomaly-types">{ruleStatus(last.anomaly)}</dd></div>
      </dl>
      <p>Débit {decimal.format(last.flowLMin)} L/min · Vibration Ch4 {decimal.format(last.vibrationCh4G)} g
        {" · "}Ch5 {decimal.format(last.vibrationCh5G)} g</p>
      <div className="table-scroll pump-history" role="region" aria-label="Dernières observations de la pompe" tabIndex={0}><table>
        <thead><tr><th scope="col">Temps simulé</th><th scope="col">Scénario</th>
          <th scope="col">État Motor 4 rejoué</th><th scope="col">Panne · Motor 4</th><th scope="col">Anomalie</th></tr></thead>
        <tbody>{rows.slice().reverse().map((row) => <tr key={row.sequence}>
          <td>{row.elapsedSeconds} s</td>
          <td>{phases[row.phase]}</td>
          <td title={row.sourceCase}>{conditions[row.referenceCondition]}</td>
          <td>{conditions[row.prediction.condition]} · {percent.format(row.prediction.score)}</td>
          <td>{ruleStatus(row.anomaly)}</td>
        </tr>)}</tbody>
      </table></div>
    </>}
  </section>;
}
