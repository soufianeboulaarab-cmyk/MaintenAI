import { useState } from "react";
import type { FormEvent } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { submit } from "../services/auth";
import { useResource } from "../services/useResource";

type Measurement = {
  id: string; measuredAt: string; temperatureC: number; vibrationMmS: number;
  currentA: number; rotationalSpeedRpm: number;
};
type Alert = { id: string; machineId: string; predictionId: string | null; severity: string; message: string; createdAt: string; acknowledgedAt: string | null };
type InterventionPriority = "LOW" | "NORMAL" | "HIGH" | "URGENT";
type Technician = { id: string; name: string };
type Intervention = { id: string; alertId: string; assigneeId: string; assigneeName: string | null;
  machineType: string; priority: InterventionPriority; description: string; status: "PLANNED" | "IN_PROGRESS" | "COMPLETED" };
type Report = { id: string; content: string; createdAt: string; flowBeforeLMin: number | null; flowAfterLMin: number | null };
type Prediction = {
  id: string; measurementId: string | null; kind: string; modelVersion: string; result: string; createdAt: string;
  simulationRunId: string | null; simulationAlertId: string | null;
};

const ai4iFields = [
  { name: "airTemperatureC", label: "Température de l’air (°C)", min: -273.14, example: 24.95 },
  { name: "processTemperatureC", label: "Température du procédé (°C)", min: -273.14, example: 35.45 },
  { name: "rotationalSpeedRpm", label: "Vitesse de rotation (tr/min)", min: 0, example: 1551 },
  { name: "torqueNm", label: "Couple (N·m)", min: 0, example: 42.8 },
  { name: "toolWearMin", label: "Usure de l’outil (min)", min: 0, example: 0 },
] as const;

const formatDate = (value: string) => new Date(value).toLocaleString("fr");
const statuses = { PLANNED: "Planifiée", IN_PROGRESS: "En cours", COMPLETED: "Terminée" };
const priorities: Record<InterventionPriority, string> = { LOW: "Basse", NORMAL: "Normale", HIGH: "Haute", URGENT: "Urgente" };

function useAction() {
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  async function run(action: () => Promise<void>) {
    setError("");
    setPending(true);
    try { await action(); }
    catch (failure) { setError(failure instanceof Error ? failure.message : "Action impossible."); }
    finally { setPending(false); }
  }
  return { pending, error, run };
}

export function MeasurementPanel({ id, canWrite }: { id: string; canWrite: boolean }) {
  const history = useResource<Measurement[]>(`/api/machines/${id}/measurements`);
  const action = useAction();
  function ingest(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const values = new FormData(form);
    void action.run(async () => {
      const measurement: Measurement = await (await submit("/api/measurements", {
        machineId: id, measuredAt: new Date().toISOString(),
        temperatureC: Number(values.get("temperatureC")), vibrationMmS: Number(values.get("vibrationMmS")),
        currentA: Number(values.get("currentA")), rotationalSpeedRpm: Number(values.get("rotationalSpeedRpm")),
      })).json();
      history.setData((data) => [measurement, ...(data ?? [])].slice(0, 30));
      form.reset();
    });
  }
  const recent = history.data?.slice(0, 12).reverse() ?? [];
  const scale = Math.max(100, ...recent.map((item) => item.temperatureC));
  return <section aria-labelledby="measurement-title">
    <h2 id="measurement-title">Mesures</h2>
    {(history.error || action.error) && <p role="alert">{history.error || action.error}</p>}
    {recent.length > 0 && <div className="panel">
      <h3>Température récente (°C)</h3>
      <div className="measure-chart" aria-hidden="true">{recent.map((item) =>
        <div key={item.id} title={`${formatDate(item.measuredAt)} · ${item.temperatureC} °C`}
          style={{ height: `${Math.max(2, item.temperatureC / scale * 100)}%` }} />)}</div>
      <div className="table-scroll"><table>
        <thead><tr><th>Mesure</th><th>°C</th><th>mm/s</th><th>A</th><th>tr/min</th></tr></thead>
        <tbody>{history.data?.map((item) => <tr key={item.id}><td>{formatDate(item.measuredAt)}</td>
          <td>{item.temperatureC}</td><td>{item.vibrationMmS}</td><td>{item.currentA}</td><td>{item.rotationalSpeedRpm}</td></tr>)}</tbody>
      </table></div>
    </div>}
    {history.data?.length === 0 && <p>Aucune mesure enregistrée.</p>}
    {!history.data && !history.error && <p role="status">Chargement des mesures…</p>}
    {canWrite && <form className="panel account-form" onSubmit={ingest}>
      <h3>Ajouter une mesure</h3>
      <label>Température (°C)<input type="number" name="temperatureC" step="any" min="-100" max="1000" required /></label>
      <label>Vibration (mm/s)<input type="number" name="vibrationMmS" step="any" min="0" max="1000" required /></label>
      <label>Courant (A)<input type="number" name="currentA" step="any" min="0" max="10000" required /></label>
      <label>Vitesse (tr/min)<input type="number" name="rotationalSpeedRpm" min="0" max="1000000" required /></label>
      <button disabled={action.pending}>Enregistrer la mesure</button>
    </form>}
  </section>;
}

export function AlertsPage({ canManage }: { canManage: boolean }) {
  const [params] = useSearchParams();
  const alertId = params.get("alerte");
  const alerts = useResource<Alert[] | Alert>(alertId ? `/api/alerts/${encodeURIComponent(alertId)}` : "/api/alerts");
  const machines = useResource<{ id: string; name: string; serialNumber: string }[]>("/api/machines");
  const [severity, setSeverity] = useState("");
  const [machineId, setMachineId] = useState("");
  const action = useAction();
  const list = Array.isArray(alerts.data) ? alerts.data : alerts.data && [alerts.data];
  const matchingAlerts = list?.filter((alert) =>
    (!severity || alert.severity === severity) && (!machineId || alert.machineId === machineId)
  );
  return <section>
    <h1>Alertes</h1>
    {alertId && <p><Link to="/alertes">Voir toutes les alertes</Link></p>}
    {(alerts.error || action.error) && <p role="alert">{alerts.error || action.error}</p>}
    {!alerts.data && !alerts.error && <p role="status">Chargement des alertes…</p>}
    {list?.length === 0 && <p>Aucune alerte.</p>}
    {!alertId && !!list?.length && <div className="panel account-form">
      <label>Criticité<select value={severity} onChange={(event) => setSeverity(event.target.value)}>
        <option value="">Toutes les criticités</option>
        <option value="WARNING">Vigilance</option>
        <option value="CRITICAL">Critique</option>
      </select></label>
      {machines.data && <label>Équipement<select value={machineId} onChange={(event) => setMachineId(event.target.value)}>
        <option value="">Tous les équipements</option>
        {machines.data.map((machine) =>
          <option key={machine.id} value={machine.id}>{machine.name} · {machine.serialNumber}</option>
        )}
      </select></label>}
    </div>}
    {!!list?.length && matchingAlerts?.length === 0 && !alertId && <p role="status">Aucune alerte ne correspond aux filtres.</p>}
    <div className="monitor-grid">{(alertId ? list?.filter((alert) => alert.id === alertId) : matchingAlerts)?.map((alert) => <article key={alert.id} className="panel">
      <h2>{alert.severity === "CRITICAL" ? "Critique" : "Vigilance"}</h2>
      <p>{alert.message}</p>
      <p>{formatDate(alert.createdAt)} · <Link to={`/equipements/${alert.machineId}`}>Fiche équipement</Link></p>
      {alert.predictionId && <p><Link to={`/analyse?equipement=${alert.machineId}#prediction-${alert.predictionId}`}>Voir l’historique des prédictions</Link></p>}
      {alert.acknowledgedAt ? <p>Acquittée le {formatDate(alert.acknowledgedAt)}</p>
        : canManage && <button disabled={action.pending} onClick={() => void action.run(async () => {
          const updated: Alert = await (await submit(`/api/alerts/${alert.id}/acknowledge`, {}, "PATCH")).json();
          alerts.setData((data) => Array.isArray(data) ? data.map((item) => item.id === updated.id ? updated : item) : updated);
        })}>Acquitter</button>}
      {canManage && <Link to={`/interventions?alerte=${alert.id}`}>Planifier une intervention</Link>}
    </article>)}</div>
  </section>;
}

export function InterventionsPage({ canManage }: { canManage: boolean }) {
  const interventions = useResource<Intervention[]>("/api/interventions");
  return <section>
    <h1>Interventions</h1>
    {interventions.error && <p role="alert">{interventions.error}</p>}
    {!interventions.data && !interventions.error && <p role="status">Chargement des interventions…</p>}
    {canManage && <InterventionPlan onPlan={(item) => interventions.setData((data) => [item, ...(data ?? [])])} />}
    {interventions.data?.length === 0 && <p>Aucune intervention.</p>}
    <div className="monitor-grid">{interventions.data?.map((item) => <InterventionCard key={item.id} item={item}
      onChange={(updated) => interventions.setData((data) => data?.map((entry) => entry.id === updated.id ? updated : entry))} />)}</div>
  </section>;
}

function InterventionPlan({ onPlan }: { onPlan: (item: Intervention) => void }) {
  const technicians = useResource<Technician[]>("/api/technicians");
  const action = useAction();
  const initialAlert = new URLSearchParams(window.location.search).get("alerte") ?? "";
  function plan(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const values = Object.fromEntries(new FormData(form));
    void action.run(async () => {
      const item: Intervention = await (await submit("/api/interventions", values)).json();
      onPlan(item);
      form.reset();
    });
  }
  return <form className="panel account-form" onSubmit={plan}>
      <h2>Planifier</h2>
      {action.error && <p role="alert">{action.error}</p>}
      <label>Identifiant de l’alerte<input name="alertId" required defaultValue={initialAlert} /></label>
      <label>Technicien<select name="assigneeId" required defaultValue="" disabled={!technicians.data?.length}>
        <option value="">Choisir un technicien</option>
        {technicians.data?.map((person) => <option key={person.id} value={person.id}>{person.name}</option>)}
      </select></label>
      {technicians.error && <p role="alert">Impossible de charger l’annuaire des techniciens.</p>}
      {!technicians.data && !technicians.error && <p role="status">Chargement des techniciens…</p>}
      {technicians.data?.length === 0 && <p role="status">Aucun technicien actif dans Keycloak.</p>}
      <label>Priorité<select name="priority" defaultValue="NORMAL">
        {Object.entries(priorities).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
      </select></label>
      <label>Description<input name="description" required maxLength={2000} /></label>
      <button disabled={action.pending || !technicians.data?.length}>Planifier</button>
    </form>;
}

function InterventionCard({ item, onChange }: { item: Intervention; onChange: (updated: Intervention) => void }) {
  const [showReports, setShowReports] = useState(false);
  const [reportsRevision, setReportsRevision] = useState(0);
  const action = useAction();
  const isPump = item.machineType === "Pompe centrifuge";
  const next = item.status === "PLANNED" ? "IN_PROGRESS" : "COMPLETED";
  return <article className="panel">
    <h2>{statuses[item.status]}</h2><p>{item.description}</p>
    <p>Priorité {priorities[item.priority]}{item.assigneeName && <> · Technicien {item.assigneeName}</>}</p>
    {action.error && <p role="alert">{action.error}</p>}
    {item.status !== "COMPLETED" && <button disabled={action.pending} onClick={() => void action.run(async () => {
      onChange(await (await submit(`/api/interventions/${item.id}/status`, { status: next }, "PATCH")).json());
    })}>{item.status === "PLANNED" ? "Démarrer" : "Terminer"}</button>}
    <button type="button" aria-expanded={showReports} onClick={() => setShowReports(!showReports)}>
      {showReports ? "Masquer les rapports" : "Afficher les rapports"}
    </button>
    {showReports && <InterventionReports interventionId={item.id} revision={reportsRevision} />}
    <form className="account-form" onSubmit={(event) => {
      event.preventDefault();
      const form = event.currentTarget;
      const values = new FormData(form);
      const content = values.get("content");
      void action.run(async () => {
        await submit(`/api/interventions/${item.id}/reports`, isPump ? {
          content, flowBeforeLMin: Number(values.get("flowBeforeLMin")), flowAfterLMin: Number(values.get("flowAfterLMin")),
        } : { content });
        setReportsRevision((revision) => revision + 1);
        setShowReports(true);
        form.reset();
      });
    }}>
      <label>Rapport d’intervention<textarea name="content" rows={3} required maxLength={4000} /></label>
      {isPump && <>
        <label>Débit avant intervention (L/min)<input type="number" name="flowBeforeLMin" min="0" max="99999999.999" step="0.001" required /></label>
        <label>Débit après intervention (L/min)<input type="number" name="flowAfterLMin" min="0" max="99999999.999" step="0.001" required /></label>
      </>}
      <button disabled={action.pending}>Ajouter le rapport</button>
    </form>
  </article>;
}

function InterventionReports({ interventionId, revision }: { interventionId: string; revision: number }) {
  const { data, error } = useResource<Report[]>(`/api/interventions/${interventionId}/reports`, revision);
  if (error) return <p role="alert">Impossible de charger les rapports de cette intervention.</p>;
  if (!data) return <p role="status">Chargement des rapports…</p>;
  if (data.length === 0) return <p role="status">Aucun rapport enregistré pour cette intervention.</p>;
  return <ul>{data.map((report) => <li key={report.id}>
    {formatDate(report.createdAt)} · {report.content}
    {report.flowBeforeLMin != null && report.flowAfterLMin != null && <div>
      Débit avant intervention {report.flowBeforeLMin.toLocaleString("fr")} L/min · Débit après intervention {report.flowAfterLMin.toLocaleString("fr")} L/min
    </div>}
  </li>)}</ul>;
}

export function AnalysisPage({ canRun }: { canRun: boolean }) {
  const [params] = useSearchParams();
  const machines = useResource<{ id: string; name: string; type: string }[]>("/api/machines");
  const [machine, setMachine] = useState(params.get("equipement") ?? "");
  const selected = machines.data?.find((item) => item.id === machine);
  const [usageRevision, setUsageRevision] = useState(0);
  return <section>
    <h1>Analyse</h1>
    {canRun && <><BaselinePanel /><ModelUsagePanel key={usageRevision} /></>}
    {machines.error && <p role="alert">{machines.error}</p>}
    <div className="panel account-form"><label>Équipement<select value={machine} onChange={(event) => setMachine(event.target.value)}>
      <option value="">Choisir un équipement</option>
      {machines.data?.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
    </select></label></div>
    {machine && <PredictionPanel key={machine} machine={machine} canRun={canRun && !!selected && selected.type !== "Pompe centrifuge"}
      onPrediction={() => setUsageRevision((revision) => revision + 1)} />}
  </section>;
}

type BaselineStatus = {
  ready: boolean;
  evaluation: { modelVersion: string; threshold: number; testRows: number; failures: number;
    precision: number; recall: number; f1: number } | null;
};

const percentage = new Intl.NumberFormat("fr", { style: "percent", maximumFractionDigits: 1 });

function BaselinePanel() {
  const { data, error } = useResource<BaselineStatus>("/api/predictions/baseline");
  const evaluation = data?.evaluation;
  return <section className="panel" aria-labelledby="baseline-title">
    <h2 id="baseline-title">Modèle de défaillance AI4I</h2>
    {error && <p role="alert">{error}</p>}
    {!data && !error && <p role="status">Vérification du service ML…</p>}
    {data && <p>{data.ready ? "Service de classification disponible." : "Service de classification indisponible."}</p>}
    {data && !evaluation && <p>Rapport d’évaluation indisponible.</p>}
    {evaluation && <>
      <h3>Évaluation sur le lot de test</h3>
      <p>{evaluation.modelVersion} · {evaluation.testRows} observations, dont {evaluation.failures} pannes</p>
      <ul>
        <li>Précision · {percentage.format(evaluation.precision)}</li>
        <li>Rappel · {percentage.format(evaluation.recall)}</li>
        <li>Score F1 · {percentage.format(evaluation.f1)}</li>
        <li>Seuil de décision · {percentage.format(evaluation.threshold)}</li>
      </ul>
    </>}
  </section>;
}

type ModelUsage = { kind: string; modelVersion: string; predictionCount: number; lastPredictionAt: string };

function ModelUsagePanel() {
  const { data, error } = useResource<ModelUsage[]>("/api/predictions/models");
  return <section className="panel" aria-labelledby="model-usage-title">
    <h2 id="model-usage-title">Versions utilisées</h2>
    {error && <p role="alert">{error}</p>}
    {!data && !error && <p role="status">Chargement des versions…</p>}
    {data?.length === 0 && <p>Aucune prédiction enregistrée.</p>}
    {data && data.length > 0 && <div className="table-scroll"><table>
      <thead><tr><th scope="col">Type</th><th scope="col">Version</th><th scope="col">Prédictions</th><th scope="col">Dernière utilisation</th></tr></thead>
      <tbody>{data.map((item) => <tr key={`${item.kind}:${item.modelVersion}`}>
        <td>{item.kind === "FAILURE" ? "Défaillance" : item.kind === "ANOMALY" ? "Anomalie" : "RUL"}</td>
        <td>{item.modelVersion}</td><td>{item.predictionCount}</td>
        <td><time dateTime={item.lastPredictionAt}>{formatDate(item.lastPredictionAt)}</time></td>
      </tr>)}</tbody>
    </table></div>}
  </section>;
}

function PredictionPanel({ machine, canRun, onPrediction }: { machine: string; canRun: boolean; onPrediction: () => void }) {
  const history = useResource<Prediction[]>(`/api/machines/${machine}/predictions`);
  const action = useAction();
  return <>
    {(history.error || action.error) && <p role="alert">{history.error || action.error}</p>}
    {canRun && <form className="panel account-form" onSubmit={(event) => {
      event.preventDefault();
      const values = new FormData(event.currentTarget);
      const ai4i = {
        productType: values.get("productType"),
        ...Object.fromEntries(ai4iFields.map(({ name }) => [name, Number(values.get(name))])),
      };
      void action.run(async () => {
        const prediction: Prediction = await (await submit("/api/predictions/run", { machineId: machine, kind: "FAILURE", ai4i })).json();
        history.setData((data) => [prediction, ...(data ?? [])].slice(0, 100));
        onPrediction();
      });
    }}>
      <h2>Défaillance (rejeu AI4I)</h2>
      <p>La durée de vie restante (RUL) est indisponible pour le moment.</p>
      <p>Les valeurs préremplies proviennent d’AI4I. Le résultat sera rattaché à cet équipement comme rejeu.</p>
      <label>Type de produit<select name="productType" defaultValue="M">
        <option value="L">L</option><option value="M">M</option><option value="H">H</option>
      </select></label>
      {ai4iFields.map(({ name, label, min, example }) => <label key={name}>{label}
        <input type="number" name={name} min={min} step="any" defaultValue={example} required />
      </label>)}
      <button disabled={action.pending}>Lancer l’analyse</button>
    </form>}
    {history.data?.length === 0 && <p>Aucune prédiction enregistrée.</p>}
    {history.data?.map((item) => <article className="panel" key={item.id} id={`prediction-${item.id}`}>
      <h2>{item.simulationRunId ? "Simulation" : item.measurementId === null ? "Rejeu AI4I" : item.kind} · {item.modelVersion}</h2>
      <p>{formatDate(item.createdAt)}</p>
      <PredictionResult item={item} />
      {item.simulationAlertId && <p><Link to={`/alertes?alerte=${item.simulationAlertId}`}>Voir l’alerte associée</Link></p>}
    </article>)}
  </>;
}

function PredictionResult({ item }: { item: Prediction }) {
  if (item.measurementId !== null) return <pre>{item.result}</pre>;
  const result = JSON.parse(item.result) as {
    failureClass: 0 | 1; failureScore: number; decisionThreshold: number; detections?: string[];
    wearCandidate?: { immediate: boolean };
    wearConfirmedAtReset?: boolean;
    prediction?: { condition: "healthy" | "unbalance" | "cavitation"; score: number };
    flowLMin?: number;
  };
  if (result.prediction) {
    const labels = { healthy: "Sain", unbalance: "Déséquilibre", cavitation: "Cavitation" };
    return <p>{labels[result.prediction.condition]} · Score {percentage.format(result.prediction.score)}
      {" · Débit "}{result.flowLMin} L/min
      {result.detections?.length ? ` · ${result.detections.join(" · ")}` : ""}
    </p>;
  }
  if (item.modelVersion === "ai4i-wear-delayed-physical-v1") {
    const failure = result.wearCandidate?.immediate || result.wearConfirmedAtReset;
    return <p>{failure ? "Panne signalée par le détecteur différé" : "Aucune panne confirmée par le détecteur différé"}
      {" · V2 à titre de comparaison "}{percentage.format(result.failureScore)}
      {result.detections?.length ? ` · ${result.detections.join(" · ")}` : ""}
    </p>;
  }
  return <p>{result.failureClass === 1 ? "Défaillance détectée" : "Pas de défaillance détectée"}
    {" · Score "}{result.failureScore.toLocaleString("fr", { maximumFractionDigits: 4 })}
    {" · Seuil "}{result.decisionThreshold.toLocaleString("fr", { maximumFractionDigits: 4 })}
    {result.detections?.length ? ` · ${result.detections.join(" · ")}` : ""}
  </p>;
}
