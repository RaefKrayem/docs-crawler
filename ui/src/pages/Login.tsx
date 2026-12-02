import { type FormEvent, useState } from "react";
import { Navigate, useLocation, useNavigate } from "react-router";

import { useLogin, useMe } from "../auth";
import { Brand } from "../Brand";

function Intro() {
  return (
    <section className="login-intro">
      <Brand size={28} />
      <div>
        <h1>Three doc sites, crawled politely and kept in versions</h1>
        <ul>
          <li>MDN, the Python docs and DevDocs</li>
          <li>Live progress from the worker containers</li>
          <li>Full-text search with highlighted snippets</li>
        </ul>
      </div>
      <p>ForwardMena · Phase 1</p>
    </section>
  );
}

export function Login() {
  const me = useMe();
  const login = useLogin();
  const navigate = useNavigate();
  const location = useLocation();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const from = (location.state as { from?: string } | null)?.from ?? "/";

  if (me.data) {
    return <Navigate to={from} replace />;
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    login.mutate({ username, password }, { onSuccess: () => navigate(from, { replace: true }) });
  }

  return (
    <div className="login-page">
      <Intro />
      <div className="login-side">
        <form className="login-form" onSubmit={submit}>
          <div>
            <h2>Sign in</h2>
            <p className="muted">Admins manage crawls. Viewers can read everything.</p>
          </div>
          {login.isError && (
            <div role="alert" className="alert">
              <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
                <circle cx="12" cy="12" r="9" />
                <path d="M12 7v6M12 16.5v.5" />
              </svg>
              {login.error.message}
            </div>
          )}
          <label>
            Username
            <input value={username} onChange={(e) => setUsername(e.target.value)} autoComplete="username" required />
          </label>
          <label>
            Password
            <input
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              autoComplete="current-password"
              aria-invalid={login.isError}
              required
            />
          </label>
          <button type="submit" className="button" disabled={login.isPending}>
            {login.isPending ? "Signing in…" : "Sign in"}
          </button>
          <p className="footnote">
            After a few wrong tries in a minute the API asks you to wait. Your session stays in HttpOnly cookies.
          </p>
        </form>
      </div>
    </div>
  );
}
