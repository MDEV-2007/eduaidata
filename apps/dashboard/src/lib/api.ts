/** Same-origin API client. Auth lives in httpOnly cookies; tokens never touch JS. */

export class ApiError extends Error {
  constructor(
    public readonly status: number,
    public readonly code: string,
    message: string,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

type Json = Record<string, unknown> | unknown[];

let refreshing: Promise<boolean> | null = null;

async function refreshSession(): Promise<boolean> {
  refreshing ??= fetch("/api/v1/auth/refresh", { method: "POST", credentials: "same-origin" })
    .then((r) => r.ok)
    .catch(() => false)
    .finally(() => {
      refreshing = null;
    });
  return refreshing;
}

async function toError(response: Response): Promise<ApiError> {
  try {
    const body = (await response.json()) as { error?: { code?: string; message?: string } };
    return new ApiError(
      response.status,
      body.error?.code ?? "http_error",
      body.error?.message ?? response.statusText,
    );
  } catch {
    return new ApiError(response.status, "http_error", response.statusText);
  }
}

export async function api<T>(
  path: string,
  init: {
    method?: string;
    body?: Json | FormData;
    query?: Record<string, string | number | undefined>;
  } = {},
): Promise<T> {
  const url = new URL(`/api/v1${path}`, window.location.origin);
  for (const [key, value] of Object.entries(init.query ?? {})) {
    if (value !== undefined && value !== "") url.searchParams.set(key, String(value));
  }
  const request = (): Promise<Response> =>
    fetch(url, {
      method: init.method ?? "GET",
      credentials: "same-origin",
      headers: init.body && !(init.body instanceof FormData) ? { "Content-Type": "application/json" } : undefined,
      body: init.body instanceof FormData ? init.body : init.body ? JSON.stringify(init.body) : undefined,
    });

  let response = await request();
  const isAuthCall = path.startsWith("/auth/login") || path.startsWith("/auth/refresh");
  if (response.status === 401 && !isAuthCall && (await refreshSession())) {
    response = await request();
  }
  if (!response.ok) throw await toError(response);
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}
