import { useEffect, useState } from "react";
import type { FormEvent } from "react";
import { Link, useParams } from "react-router-dom";
import { apiFetch, submit } from "../services/auth";

type Site = { id: string; name: string; location: string; description: string | null };
type Machine = {
  id: string; siteId: string; siteName: string; name: string; serialNumber: string;
  type: string; status: keyof typeof statuses; description: string | null; commissionedAt: string | null;
};

const statuses = { ACTIVE: "Active", UNAVAILABLE: "Indisponible", MAINTENANCE: "En maintenance", DISABLED: "Désactivée" };

async function read<T>(path: string, signal: AbortSignal): Promise<T> {
  const response = await apiFetch(path, { signal });
  if (response.status === 404) throw new Error("Équipement introuvable.");
  if (!response.ok) throw new Error("Les données sont momentanément indisponibles.");
  return response.json();
}

function useResource<T>(path: string) {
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

export function SitesPage({ canWrite }: { canWrite: boolean }) {
  const sites = useResource<Site[]>("/api/sites");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    setSaving(true);
    setError("");
    try {
      const site: Site = await (await submit("/api/sites", Object.fromEntries(new FormData(form)))).json();
      sites.setData((current) => [...(current ?? []), site].sort((a, b) => a.name.localeCompare(b.name)));
      form.reset();
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "La création du site a échoué.");
    } finally {
      setSaving(false);
    }
  }

  return <section>
    <h1>Sites</h1>
    {(sites.error || error) && <p role="alert">{sites.error || error}</p>}
    {sites.data && <div className="panel">
      {sites.data.length ? <ul>{sites.data.map((site) => (
        <li key={site.id}><strong>{site.name}</strong> · {site.location}{site.description && <p>{site.description}</p>}</li>
      ))}</ul> : <p>Aucun site enregistré.</p>}
    </div>}
    {!sites.data && !sites.error && <p role="status">Chargement des sites…</p>}
    {canWrite && sites.data && <form className="panel account-form" onSubmit={create}>
      <h2>Créer un site</h2>
      <label>Nom<input name="name" required maxLength={120} /></label>
      <label>Localisation<input name="location" required maxLength={160} /></label>
      <label>Description<input name="description" maxLength={2000} /></label>
      <button disabled={saving}>{saving ? "Création…" : "Créer le site"}</button>
    </form>}
  </section>;
}

export function MachinesPage({ canWrite }: { canWrite: boolean }) {
  const machines = useResource<Machine[]>("/api/machines");
  return <section>
    <h1>Équipements</h1>
    {machines.error && <p role="alert">{machines.error}</p>}
    {machines.data && <div className="panel">
      {machines.data.length ? <ul>{machines.data.map((machine) => (
        <li key={machine.id}><Link to={machine.id}>{machine.name}</Link> · {machine.siteName} · {statuses[machine.status]}</li>
      ))}</ul> : <p>Aucun équipement enregistré.</p>}
    </div>}
    {!machines.data && !machines.error && <p role="status">Chargement des équipements…</p>}
    {canWrite && machines.data && <MachineForm onSave={(machine) => {
      machines.setData((current) => [...(current ?? []), machine].sort((a, b) => a.name.localeCompare(b.name)));
    }} />}
  </section>;
}

export function MachinePage({ canWrite }: { canWrite: boolean }) {
  const { id } = useParams();
  return id ? <MachineDetail key={id} id={id} canWrite={canWrite} /> : null;
}

function MachineDetail({ id, canWrite }: { id: string; canWrite: boolean }) {
  const machine = useResource<Machine>("/api/machines/" + encodeURIComponent(id));
  const item = machine.data;
  return <section>
    <p><Link to="/equipements">Retour aux équipements</Link></p>
    <h1>{item?.name ?? "Fiche équipement"}</h1>
    {machine.error && <p role="alert">{machine.error}</p>}
    {!item && !machine.error && <p role="status">Chargement de la fiche…</p>}
    {item && <>
      <dl className="panel">
        <dt>Site</dt><dd>{item.siteName}</dd>
        <dt>Numéro de série</dt><dd>{item.serialNumber}</dd>
        <dt>Type</dt><dd>{item.type}</dd>
        <dt>Statut</dt><dd>{statuses[item.status]}</dd>
        {item.description && <><dt>Description</dt><dd>{item.description}</dd></>}
      </dl>
      {canWrite && <MachineForm machine={item} onSave={machine.setData} />}
    </>}
  </section>;
}

function MachineForm({ machine, onSave }: { machine?: Machine; onSave: (machine: Machine) => void }) {
  const sites = useResource<Site[]>("/api/sites");
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState<{ text: string; error: boolean }>();

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    setSaving(true);
    setMessage(undefined);
    try {
      const body = { ...Object.fromEntries(new FormData(form)), commissionedAt: machine?.commissionedAt ?? null };
      const path = machine ? "/api/machines/" + machine.id : "/api/machines";
      const saved = await (await submit(path, body, machine ? "PUT" : "POST")).json();
      onSave(saved);
      if (!machine) form.reset();
      setMessage({ text: "Équipement enregistré.", error: false });
    } catch (failure) {
      setMessage({ text: failure instanceof Error ? failure.message : "L’enregistrement a échoué.", error: true });
    } finally {
      setSaving(false);
    }
  }

  if (sites.error) return <p role="alert">{sites.error}</p>;
  if (!sites.data) return <p role="status">Chargement des sites…</p>;
  if (!sites.data.length) return <p>Crée d’abord un <Link to="/sites">site</Link> pour pouvoir ajouter un équipement.</p>;

  return <form className="panel account-form" onSubmit={save}>
    <h2>{machine ? "Modifier l’équipement" : "Ajouter un équipement"}</h2>
    <label>Site<select name="siteId" defaultValue={machine?.siteId} required>
      {sites.data.map((site) => <option key={site.id} value={site.id}>{site.name}</option>)}
    </select></label>
    <label>Nom<input name="name" defaultValue={machine?.name} required maxLength={120} /></label>
    <label>Numéro de série<input name="serialNumber" defaultValue={machine?.serialNumber} required maxLength={120} /></label>
    <label>Type<input name="type" defaultValue={machine?.type} required maxLength={120} /></label>
    <label>Statut<select name="status" defaultValue={machine?.status ?? "ACTIVE"} required>
      {Object.entries(statuses).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
    </select></label>
    <label>Description<input name="description" defaultValue={machine?.description ?? ""} maxLength={2000} /></label>
    {message && <p role={message.error ? "alert" : "status"}>{message.text}</p>}
    <button disabled={saving}>{saving ? "Enregistrement…" : "Enregistrer"}</button>
  </form>;
}

export function DashboardPage() {
  const machines = useResource<Machine[]>("/api/machines");
  const data = machines.data;
  return <section>
    <h1>Tableau de bord</h1>
    {machines.error && <p role="alert">{machines.error}</p>}
    {!machines.data && !machines.error && <p role="status">Chargement du tableau de bord…</p>}
    {data && <div className="panel">
      <p><strong>{data.length}</strong> équipements enregistrés</p>
      <ul>{Object.entries(statuses).map(([status, label]) => (
        <li key={status}>{label} · {data.filter((machine) => machine.status === status).length}</li>
      ))}</ul>
      <Link to="/equipements">Consulter les équipements</Link>
    </div>}
  </section>;
}
