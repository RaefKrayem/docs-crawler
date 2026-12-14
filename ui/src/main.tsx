import { QueryCache, QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { lazy, StrictMode, Suspense } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, Route, Routes } from "react-router";

import { ApiError } from "./api";
import { ME, RequireLogin } from "./auth";
import { Layout } from "./Layout";
import { Ask } from "./pages/Ask";
import { Dashboard } from "./pages/Dashboard";
import { Document } from "./pages/Document";
import { Login } from "./pages/Login";
import { Search } from "./pages/Search";
// Latin letters only, in the weights styles.css uses; bundled, so no font comes from another site.
import "@fontsource/inter/latin-400.css";
import "@fontsource/inter/latin-500.css";
import "@fontsource/inter/latin-600.css";
import "@fontsource/space-grotesk/latin-500.css";
import "@fontsource/space-grotesk/latin-600.css";
import "@fontsource/jetbrains-mono/latin-400.css";
import "@fontsource/jetbrains-mono/latin-500.css";
import "./styles.css";

// The graph page brings Cytoscape (about 400 kB): it loads only when the page is opened.
const Graph = lazy(() => import("./pages/Graph").then((module) => ({ default: module.Graph })));

const queryClient = new QueryClient({
  // A 401 that survived the refresh means the session is over: check "who am I" again,
  // which fails too, so the login guard sends the user to the login page. (Not for the
  // "who am I" query itself, which would then check itself forever.)
  queryCache: new QueryCache({
    onError: (error, query) => {
      if (error instanceof ApiError && error.status === 401 && query.queryKey[0] !== ME[0]) {
        void queryClient.invalidateQueries({ queryKey: ME });
      }
    },
  }),
  defaultOptions: { queries: { retry: 1, refetchOnWindowFocus: false } },
});

const root = document.getElementById("root");
if (!root) {
  throw new Error("index.html has no #root element");
}

createRoot(root).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <Routes>
          <Route path="/login" element={<Login />} />
          <Route
            element={
              <RequireLogin>
                <Layout />
              </RequireLogin>
            }
          >
            <Route index element={<Dashboard />} />
            <Route path="search" element={<Search />} />
            <Route path="ask" element={<Ask />} />
            <Route
              path="graph"
              element={
                <Suspense fallback={<p className="muted">Loading the graph page…</p>}>
                  <Graph />
                </Suspense>
              }
            />
            <Route path="documents/:id" element={<Document />} />
            <Route path="*" element={<p className="muted">There is no page at this address.</p>} />
          </Route>
        </Routes>
      </BrowserRouter>
    </QueryClientProvider>
  </StrictMode>,
);
