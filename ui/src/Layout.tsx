import { NavLink, Outlet } from "react-router";

import { useLogout, useMe } from "./auth";
import { Brand } from "./Brand";

export function Layout() {
  const me = useMe();
  const logout = useLogout();
  return (
    <div className="shell">
      <header className="topbar">
        <div className="topbar-inner">
          <Brand />
          <nav>
            <NavLink to="/" end>
              Dashboard
            </NavLink>
            <NavLink to="/search">Search</NavLink>
            <NavLink to="/ask">Ask</NavLink>
            <NavLink to="/graph">Graph</NavLink>
          </nav>
          {me.data && (
            <div className="user">
              <span>{me.data.username}</span>
              <span className={`role ${me.data.role}`}>{me.data.role}</span>
              <button type="button" className="link-button" onClick={() => logout.mutate()} disabled={logout.isPending}>
                Log out
              </button>
            </div>
          )}
        </div>
      </header>
      <main>
        <Outlet />
      </main>
    </div>
  );
}
