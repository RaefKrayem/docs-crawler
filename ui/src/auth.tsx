import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { Navigate, useLocation, useNavigate } from "react-router";

import { api } from "./api";
import type { Me } from "./types";

export const ME = ["me"];

/** The logged-in user, or an error (401) when nobody is. */
export function useMe() {
  return useQuery({ queryKey: ME, queryFn: () => api.get<Me>("/auth/me"), retry: false });
}

/** Shows `children` to a logged-in user; sends anyone else to the login page. */
export function RequireLogin({ children }: { children: ReactNode }) {
  const me = useMe();
  const location = useLocation();
  if (me.isPending) {
    return <p className="muted">Loading…</p>;
  }
  if (me.isError) {
    return <Navigate to="/login" replace state={{ from: location.pathname + location.search }} />;
  }
  return children;
}

export function useLogin() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (form: { username: string; password: string }) => api.post<Me>("/auth/login", form),
    onSuccess: (me) => queryClient.setQueryData(ME, me),
  });
}

export function useLogout() {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  return useMutation({
    mutationFn: () => api.post<void>("/auth/logout"),
    onSettled: () => {
      queryClient.clear(); // nothing of this user's data stays in the page
      navigate("/login", { replace: true });
    },
  });
}
