// Calls to the API. The session lives in HttpOnly cookies the browser sends by itself; this
// file only adds JSON, error messages, and one retry after refreshing an expired session.

export class ApiError extends Error {
  readonly status: number;

  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

// Only one refresh at a time: the API treats a refresh token sent twice as stolen and ends
// every session, so calls that fail together must share one refresh instead of each
// sending the same token.
let refreshing: Promise<boolean> | null = null;

// These answer 401 for a wrong password or an ended session, which a refresh cannot fix.
const NO_REFRESH = new Set(["/auth/login", "/auth/refresh", "/auth/logout"]);

function refreshSession(): Promise<boolean> {
  refreshing ??= fetch("/api/auth/refresh", { method: "POST", credentials: "same-origin" })
    .then((response) => response.ok)
    .catch(() => false)
    .finally(() => {
      refreshing = null;
    });
  return refreshing;
}

async function request<T>(
  method: string,
  path: string,
  body?: unknown,
  headers: Record<string, string> = {},
  retry = true,
): Promise<T> {
  const response = await fetch(`/api${path}`, {
    method,
    credentials: "same-origin",
    headers: body === undefined ? headers : { ...headers, "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  // An expired access token: refresh once and try again (with the same headers, so an
  // Idempotency-Key makes the second try safe).
  if (response.status === 401 && retry && !NO_REFRESH.has(path)) {
    if (await refreshSession()) {
      return request<T>(method, path, body, headers, false);
    }
  }
  if (!response.ok) {
    throw new ApiError(response.status, await errorMessage(response));
  }
  if (response.status === 204) {
    return undefined as T;
  }
  return (await response.json()) as T;
}

/** The API's own message: "detail" is a string, or a list of validation errors. */
async function errorMessage(response: Response): Promise<string> {
  try {
    const { detail } = (await response.json()) as { detail?: unknown };
    if (typeof detail === "string") {
      return detail;
    }
    if (Array.isArray(detail)) {
      return detail.map((problem: { msg?: string }) => problem.msg ?? "invalid").join("; ");
    }
  } catch {
    // not JSON: fall back to the status text below
  }
  return `${response.status} ${response.statusText}`;
}

/** How often live views (the dashboard) ask the API again. */
export const REFRESH_EVERY_MS = 2000;

export const api = {
  get: <T>(path: string) => request<T>("GET", path),
  post: <T>(path: string, body?: unknown, headers?: Record<string, string>) =>
    request<T>("POST", path, body, headers),
};

/** A random Idempotency-Key. getRandomValues, unlike randomUUID, also works over plain HTTP. */
export function newIdempotencyKey(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
}
