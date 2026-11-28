import { Navigate, Route, Routes } from "react-router-dom";
import { AppLayout } from "./layouts/AppLayout";
import { SectionPage } from "./pages/SectionPage";

const sections = [
  { path: "/tableau-de-bord", title: "Tableau de bord", description: "Les indicateurs de supervision s’afficheront ici après intégration des données métier." },
  { path: "/sites", title: "Sites", description: "La gestion des sites arrive avec les premières fonctions métier." },
  { path: "/equipements", title: "Équipements", description: "La liste des machines arrive avec le module équipements." },
  { path: "/alertes", title: "Alertes", description: "Les alertes seront affichées après intégration des règles de surveillance." },
  { path: "/interventions", title: "Interventions", description: "Le suivi des interventions sera disponible après intégration du module maintenance." },
  { path: "/analyse", title: "Analyse", description: "Les résultats d’analyse s’afficheront après intégration du service ML." },
  { path: "/administration/utilisateurs", title: "Administration", description: "La gestion des comptes arrive après la mise en place de l’authentification." },
  { path: "/connexion", title: "Connexion", description: "La connexion utilisateur sera activée au jalon MVP." },
] as const;

export function App() {
  return (
    <Routes>
      <Route element={<AppLayout sections={sections} />}>
        <Route index element={<Navigate to="/tableau-de-bord" replace />} />
        {sections.map(({ path, title, description }) => (
          <Route key={path} path={path} element={<SectionPage title={title} description={description} />} />
        ))}
        <Route path="*" element={<SectionPage title="Page introuvable" description="Choisis une section dans la navigation." />} />
      </Route>
    </Routes>
  );
}
