import { NavLink, Outlet } from "react-router";

import { useLogout, useMe } from "./auth";

export function Layout() {
  const me = useMe();
  const logout = useLogout();
  return (
    <>
      <header className="topbar">
        <span className="brand">docs-crawler</span>
        <nav>
          <NavLink to="/" end>
            Dashboard
          </NavLink>
          <NavLink to="/search">Search</NavLink>
        </nav>
        {me.data && (
          <span className="user">
            {me.data.username} <span className={`badge ${me.data.role}`}>{me.data.role}</span>
            <button type="button" onClick={() => logout.mutate()} disabled={logout.isPending}>
              Log out
            </button>
          </span>
        )}
      </header>
      <main>
        <Outlet />
      </main>
    </>
  );
}
