import { AlertsPage, AnalysisPage, InterventionsPage } from "./pages/MonitoringPages";
import { useEffect, useState } from "react";
import type { ReactNode } from "react";
import { Navigate, Route, Routes } from "react-router-dom";
import { AppLayout } from "./layouts/AppLayout";
import { SectionPage } from "./pages/SectionPage";
import { DashboardPage } from "./pages/DashboardPage";
import { MachinePage, MachinesPage, SitesPage } from "./pages/EquipmentPages";
import { LoginPage } from "./pages/LoginPage";
import { currentAccount, initializeAuth, signOut } from "./services/auth";

const sections = [
  { path: "/tableau-de-bord", title: "Tableau de bord" },
  { path: "/sites", title: "Sites" },
  { path: "/equipements", title: "Équipements" },
  { path: "/alertes", title: "Alertes", description: "Les alertes seront affichées après intégration des règles de surveillance." },
  { path: "/interventions", title: "Interventions", description: "Le suivi des interventions sera disponible après intégration du module maintenance." },
  { path: "/analyse", title: "Analyse", description: "Les résultats d’analyse s’afficheront après intégration du service ML." },
] satisfies readonly { path: string; title: string; description?: string }[];

export function App() {
  const [account, setAccount] = useState<ReturnType<typeof currentAccount> | null>();
  const [error, setError] = useState("");

  useEffect(() => {
    const controller = new AbortController();
    initializeAuth().then((authenticated) => {
      if (!controller.signal.aborted) setAccount(authenticated ? currentAccount() : null);
    }).catch(() => {
      if (!controller.signal.aborted) setError("Le service de connexion est indisponible.");
    });
    return () => controller.abort();
  }, []);

  async function logout() {
    setError("");
    try {
      await signOut();
      setAccount(null);
    } catch {
      setError("La déconnexion a échoué. Réessaie.");
    }
  }

  if (account === undefined) {
    return <main>{error ? <p role="alert">{error}</p> : <p role="status">Chargement…</p>}</main>;
  }

  const applicationRoles = ["SUPER_ADMIN", "INDUSTRIAL_ADMIN", "MAINTENANCE_MANAGER", "TECHNICIAN", "ANALYST"];
  if (account && !account.roles.some((role) => applicationRoles.includes(role))) {
    return (
      <main>
        <h1>Accès en attente</h1>
        <div className="panel account-form">
          <p>Ton compte est enregistré. Demande à un administrateur de t’attribuer un rôle MaintenAI.</p>
          <button onClick={logout}>Se déconnecter</button>
          {error && <p role="alert">{error}</p>}
        </div>
      </main>
    );
  }

  const canWrite = account?.roles.some((role) => role === "SUPER_ADMIN" || role === "INDUSTRIAL_ADMIN") ?? false;
  const canManage = account?.roles.some((role) => role === "SUPER_ADMIN" || role === "MAINTENANCE_MANAGER") ?? false;
  const canIntervene = canManage || (account?.roles.includes("TECHNICIAN") ?? false);
  const canRun = canManage || (account?.roles.includes("ANALYST") ?? false);
  const navigation = sections.filter(({ path }) => path !== "/interventions" || canIntervene);
  const pageByPath: Record<string, ReactNode> = {
    "/tableau-de-bord": <DashboardPage canRun={canRun} />,
    "/sites": <SitesPage canWrite={canWrite} />,
    "/equipements": <MachinesPage canWrite={canWrite} />,
    "/alertes": <AlertsPage canManage={canManage} />,
    "/interventions": canIntervene ? <InterventionsPage canManage={canManage} /> : <Navigate to="/" replace />,
    "/analyse": <AnalysisPage canRun={canRun} />,
  };

  return (
    <Routes>
      <Route path="/connexion" element={account
        ? <Navigate to="/tableau-de-bord" replace />
        : <main><LoginPage /></main>} />
      <Route element={account
        ? <AppLayout sections={navigation} email={account.email} onLogout={logout} error={error} />
        : <Navigate to="/connexion" replace />}>
        <Route index element={<Navigate to="/tableau-de-bord" replace />} />
        {sections.map(({ path, title, description }) => (
          <Route key={path} path={path} element={pageByPath[path] ?? <SectionPage title={title} description={description ?? ""} />} />
        ))}
        <Route path="/equipements/:id" element={<MachinePage canWrite={canWrite} />} />
        <Route path="*" element={<SectionPage title="Page introuvable" description="Choisis une section dans la navigation." />} />
      </Route>
    </Routes>
  );
}
