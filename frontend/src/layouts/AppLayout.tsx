import { NavLink, Outlet } from "react-router-dom";
import { ApiStatus } from "../components/ApiStatus";

export function AppLayout({ sections, email, onLogout, error }: {
  sections: readonly { path: string; title: string }[];
  email: string;
  onLogout: () => void;
  error: string;
}) {
  return (
    <div className="shell">
      <aside>
        <div className="brand">MaintenAI</div>
        <nav aria-label="Navigation principale">
          {sections.map(({ path, title }) => <NavLink key={path} to={path}>{title}</NavLink>)}
        </nav>
      </aside>
      <div className="workspace">
        <header>
          <ApiStatus />
          <div className="api-status"><span>{email}</span><button onClick={onLogout}>Se déconnecter</button></div>
        </header>
        <main>{error && <p role="alert">{error}</p>}<Outlet /></main>
      </div>
    </div>
  );
}
