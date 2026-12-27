import { useState } from "react";
import { Link } from "react-router-dom";
import { useResource } from "../services/useResource";
import { Ai4iSimulationPanel } from "./Ai4iSimulationPanel";
import { PumpSimulationPanel } from "./PumpSimulationPanel";

type Dashboard = {
  counts: {
    machines: number; activeMachines: number; unavailableMachines: number; maintenanceMachines: number;
    disabledMachines: number; recentMeasurements: number; openAlerts: number; openCriticalAlerts: number;
  };
  recentAlerts: { id: string; machineId: string; severity: "CRITICAL" | "WARNING"; message: string;
    createdAt: string; acknowledgedAt: string | null }[];
};

type Equipment = { id: string; name: string; type: string; status: string };
const simulationTypes = new Set(["Tour CNC", "Fraiseuse CNC", "Pompe centrifuge"]);

export function DashboardPage({ canRun }: { canRun: boolean }) {
  const [alertRevision, setAlertRevision] = useState(0);
  const { data, error } = useResource<Dashboard>("/api/dashboard", alertRevision);
  const refreshAlerts = () => setAlertRevision((revision) => revision + 1);
  const machines = useResource<Equipment[]>("/api/machines");
  const [equipment, setEquipment] = useState("");
  const simulatable = machines.data?.filter((machine) => machine.status === "ACTIVE" && simulationTypes.has(machine.type));
  return <section>
    <h1>Tableau de bord</h1>
    {error && <p role="alert">{error}</p>}
    {!data && !error && <p role="status">Chargement du tableau de bord…</p>}
    {canRun && <>
      <div className="panel simulation-equipment">
        <label className="account-form">
          Équipement de simulation
          <select value={equipment} onChange={(event) => setEquipment(event.target.value)}>
            <option value="">Choisir un équipement</option>
            {simulatable?.map((machine) => <option key={machine.id} value={machine.id}>{machine.name}</option>)}
          </select>
        </label>
        {!!simulatable?.length && <p>Les simulations lancées continuent lorsque tu changes d’équipement.</p>}
        {machines.error && <p role="alert">{machines.error}</p>}
        {simulatable?.length === 0 && <p>Aucun équipement de simulation actif. <Link to="/equipements">Voir les équipements</Link></p>}
      </div>
      {simulatable?.map((machine) => <div key={machine.id} hidden={equipment !== machine.id}>
        {machine.type === "Pompe centrifuge"
          ? <PumpSimulationPanel equipmentLabel={machine.name} machineId={machine.id} onAlert={refreshAlerts} />
          : <Ai4iSimulationPanel equipmentLabel={machine.name} machineId={machine.id} onAlert={refreshAlerts} />}
      </div>)}
    </>}
    {data && <>
      <div className="monitor-grid">
        <div className="panel">
          <h2>Équipements</h2>
          <p><strong>{data.counts.machines}</strong> au total</p>
          <ul>
            <li>Actifs · {data.counts.activeMachines}</li>
            <li>Indisponibles · {data.counts.unavailableMachines}</li>
            <li>En maintenance · {data.counts.maintenanceMachines}</li>
            <li>Désactivés · {data.counts.disabledMachines}</li>
          </ul>
          <Link to="/equipements">Consulter les équipements</Link>
        </div>
        <div className="panel">
          <h2>Mesures et alertes</h2>
          <ul>
            <li>Mesures des dernières 24 h · {data.counts.recentMeasurements}</li>
            <li>Alertes à acquitter · {data.counts.openAlerts}</li>
            <li>Dont critiques · {data.counts.openCriticalAlerts}</li>
          </ul>
          <Link to="/alertes">Consulter les alertes</Link>
        </div>
      </div>
      <h2>Alertes récentes</h2>
      {data.recentAlerts.length === 0 && <p>Aucune alerte enregistrée.</p>}
      <div className="monitor-grid">{data.recentAlerts.map((alert) => <article key={alert.id} className="panel">
        <strong>{alert.severity === "CRITICAL" ? "Critique" : "Vigilance"}</strong> · {alert.acknowledgedAt ? "Acquittée" : "À acquitter"}
        <p>{alert.message}</p>
        <p><time dateTime={alert.createdAt}>{new Date(alert.createdAt).toLocaleString("fr")}</time></p>
        <Link to={`/equipements/${alert.machineId}`}>Voir l’équipement</Link>
      </article>)}</div>
    </>}
  </section>;
}
