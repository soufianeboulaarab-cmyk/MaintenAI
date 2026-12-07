import { useState } from "react";
import type { FormEvent } from "react";
import { Link } from "react-router-dom";
import { apiFetch, submit } from "../services/auth";
import { useResource } from "../services/useResource";

type Measurement = {
  id: string; measuredAt: string; temperatureC: number; vibrationMmS: number;
  currentA: number; rotationalSpeedRpm: number;
};
type Alert = { id: string; machineId: string; severity: string; message: string; createdAt: string; acknowledgedAt: string | null };
type Intervention = { id: string; alertId: string; assigneeId: string; description: string; status: "PLANNED" | "IN_PROGRESS" | "COMPLETED" };
type Report = { id: string; content: string; createdAt: string };
type Prediction = { id: string; measurementId: string | null; kind: string; modelVersion: string; result: string; createdAt: string };

const ai4iFields = [
  { name: "airTemperatureC", label: "Température de l’air (°C)", min: -273.14, example: 24.95 },
  { name: "processTemperatureC", label: "Température du procédé (°C)", min: -273.14, example: 35.45 },
  { name: "rotationalSpeedRpm", label: "Vitesse de rotation (tr/min)", min: 0, example: 1551 },
  { name: "torqueNm", label: "Couple (N·m)", min: 0, example: 42.8 },
  { name: "toolWearMin", label: "Usure de l’outil (min)", min: 0, example: 0 },
] as const;

const formatDate = (value: string) => new Date(value).toLocaleString("fr");
const statuses = { PLANNED: "Planifiée", IN_PROGRESS: "En cours", COMPLETED: "Terminée" };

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
  const alerts = useResource<Alert[]>("/api/alerts");
  const action = useAction();
  return <section>
    <h1>Alertes</h1>
    {(alerts.error || action.error) && <p role="alert">{alerts.error || action.error}</p>}
    {!alerts.data && !alerts.error && <p role="status">Chargement des alertes…</p>}
    {alerts.data?.length === 0 && <p>Aucune alerte.</p>}
    <div className="monitor-grid">{alerts.data?.map((alert) => <article key={alert.id} className="panel">
      <h2>{alert.severity === "CRITICAL" ? "Critique" : "Vigilance"}</h2>
      <p>{alert.message}</p>
      <p>{formatDate(alert.createdAt)} · <Link to={`/equipements/${alert.machineId}`}>Fiche équipement</Link></p>
      {alert.acknowledgedAt ? <p>Acquittée le {formatDate(alert.acknowledgedAt)}</p>
        : canManage && <button disabled={action.pending} onClick={() => void action.run(async () => {
          const updated: Alert = await (await submit(`/api/alerts/${alert.id}/acknowledge`, {}, "PATCH")).json();
          alerts.setData((data) => data?.map((item) => item.id === updated.id ? updated : item));
        })}>Acquitter</button>}
      {canManage && <Link to={`/interventions?alerte=${alert.id}`}>Planifier une intervention</Link>}
    </article>)}</div>
  </section>;
}

export function InterventionsPage({ canManage }: { canManage: boolean }) {
  const interventions = useResource<Intervention[]>("/api/interventions");
  const action = useAction();
  const initialAlert = new URLSearchParams(window.location.search).get("alerte") ?? "";
  function plan(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const values = Object.fromEntries(new FormData(form));
    void action.run(async () => {
      const item: Intervention = await (await submit("/api/interventions", values)).json();
      interventions.setData((data) => [item, ...(data ?? [])]);
      form.reset();
    });
  }
  return <section>
    <h1>Interventions</h1>
    {(interventions.error || action.error) && <p role="alert">{interventions.error || action.error}</p>}
    {!interventions.data && !interventions.error && <p role="status">Chargement des interventions…</p>}
    {canManage && <form className="panel account-form" onSubmit={plan}>
      <h2>Planifier</h2>
      <label>Identifiant de l’alerte<input name="alertId" required defaultValue={initialAlert} /></label>
      <label>Identifiant Keycloak du technicien<input name="assigneeId" required /></label>
      <label>Description<input name="description" required maxLength={2000} /></label>
      <button disabled={action.pending}>Planifier</button>
    </form>}
    {interventions.data?.length === 0 && <p>Aucune intervention.</p>}
    <div className="monitor-grid">{interventions.data?.map((item) => <InterventionCard key={item.id} item={item}
      onChange={(updated) => interventions.setData((data) => data?.map((entry) => entry.id === updated.id ? updated : entry))} />)}</div>
  </section>;
}

function InterventionCard({ item, onChange }: { item: Intervention; onChange: (updated: Intervention) => void }) {
  const [reports, setReports] = useState<Report[]>();
  const action = useAction();
  const next = item.status === "PLANNED" ? "IN_PROGRESS" : "COMPLETED";
  return <article className="panel">
    <h2>{statuses[item.status]}</h2><p>{item.description}</p>
    {action.error && <p role="alert">{action.error}</p>}
    {item.status !== "COMPLETED" && <button disabled={action.pending} onClick={() => void action.run(async () => {
      onChange(await (await submit(`/api/interventions/${item.id}/status`, { status: next }, "PATCH")).json());
    })}>{item.status === "PLANNED" ? "Démarrer" : "Terminer"}</button>}
    {reports ? <ul>{reports.map((report) => <li key={report.id}>{formatDate(report.createdAt)} · {report.content}</li>)}</ul>
      : <button disabled={action.pending} onClick={() => void action.run(async () => {
        const response = await apiFetch(`/api/interventions/${item.id}/reports`);
        if (!response.ok) throw new Error("Rapports indisponibles.");
        setReports(await response.json());
      })}>Afficher les rapports</button>}
    <form className="account-form" onSubmit={(event) => {
      event.preventDefault();
      const form = event.currentTarget;
      const content = new FormData(form).get("content");
      void action.run(async () => {
        const report: Report = await (await submit(`/api/interventions/${item.id}/reports`, { content })).json();
        setReports((previous) => previous ? [report, ...previous] : undefined);
        form.reset();
      });
    }}>
      <label>Rapport d’intervention<input name="content" required maxLength={4000} /></label>
      <button disabled={action.pending}>Ajouter le rapport</button>
    </form>
  </article>;
}

export function AnalysisPage({ canRun }: { canRun: boolean }) {
  const machines = useResource<{ id: string; name: string }[]>("/api/machines");
  const [machine, setMachine] = useState("");
  return <section>
    <h1>Analyse</h1>
    {machines.error && <p role="alert">{machines.error}</p>}
    <div className="panel account-form"><label>Équipement<select value={machine} onChange={(event) => setMachine(event.target.value)}>
      <option value="">Choisir un équipement</option>
      {machines.data?.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
    </select></label></div>
    {machine && <PredictionPanel key={machine} machine={machine} canRun={canRun} />}
  </section>;
}

function PredictionPanel({ machine, canRun }: { machine: string; canRun: boolean }) {
  const history = useResource<Prediction[]>(`/api/machines/${machine}/predictions`);
  const action = useAction();
  const [kind, setKind] = useState("FAILURE");
  return <>
    {(history.error || action.error) && <p role="alert">{history.error || action.error}</p>}
    {canRun && <form className="panel account-form" onSubmit={(event) => {
      event.preventDefault();
      const values = new FormData(event.currentTarget);
      const ai4i = kind === "FAILURE" ? {
        productType: values.get("productType"),
        ...Object.fromEntries(ai4iFields.map(({ name }) => [name, Number(values.get(name))])),
      } : undefined;
      void action.run(async () => {
        const prediction: Prediction = await (await submit("/api/predictions/run", { machineId: machine, kind, ai4i })).json();
        history.setData((data) => [prediction, ...(data ?? [])].slice(0, 100));
      });
    }}>
      <label>Analyse<select value={kind} onChange={(event) => setKind(event.target.value)}><option value="FAILURE">Défaillance (rejeu AI4I)</option><option value="ANOMALY">Anomalie</option>
        <option value="RUL">Durée de vie restante</option></select></label>
      {kind === "FAILURE" && <>
        <p>Les valeurs préremplies proviennent d’AI4I. Le résultat sera rattaché à cet équipement comme rejeu.</p>
        <label>Type de produit<select name="productType" defaultValue="M">
          <option value="L">L</option><option value="M">M</option><option value="H">H</option>
        </select></label>
        {ai4iFields.map(({ name, label, min, example }) => <label key={name}>{label}
          <input type="number" name={name} min={min} step="any" defaultValue={example} required />
        </label>)}
      </>}
      <button disabled={action.pending}>Lancer l’analyse</button>
    </form>}
    {history.data?.length === 0 && <p>Aucune prédiction enregistrée.</p>}
    {history.data?.map((item) => <article className="panel" key={item.id}>
      <h2>{item.measurementId === null ? "Rejeu AI4I" : item.kind} · {item.modelVersion}</h2>
      <p>{formatDate(item.createdAt)}</p>
      <PredictionResult item={item} />
    </article>)}
  </>;
}

function PredictionResult({ item }: { item: Prediction }) {
  if (item.measurementId !== null) return <pre>{item.result}</pre>;
  const result = JSON.parse(item.result) as { failureClass: 0 | 1; failureScore: number; decisionThreshold: number };
  return <p>{result.failureClass === 1 ? "Défaillance détectée" : "Pas de défaillance détectée"}
    {" · Score "}{result.failureScore.toLocaleString("fr", { maximumFractionDigits: 4 })}
    {" · Seuil "}{result.decisionThreshold.toLocaleString("fr", { maximumFractionDigits: 4 })}
  </p>;
}
