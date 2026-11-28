import { NavLink, Outlet } from "react-router-dom";
import { ApiStatus } from "../components/ApiStatus";

export function AppLayout({ sections }: { sections: readonly { path: string; title: string }[] }) {
  return (
    <div className="shell">
      <aside>
        <div className="brand">MaintenAI</div>
        <nav aria-label="Navigation principale">
          {sections.map(({ path, title }) => <NavLink key={path} to={path}>{title}</NavLink>)}
        </nav>
      </aside>
      <div className="workspace">
        <header><ApiStatus /></header>
        <main><Outlet /></main>
      </div>
    </div>
  );
}
