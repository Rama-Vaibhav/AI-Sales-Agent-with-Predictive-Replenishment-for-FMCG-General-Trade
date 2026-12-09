/** Typed fetch wrapper for the FastAPI backend. Errors come back as ApiError with the server's code and message. */

const BASE = (import.meta.env.VITE_API_BASE as string | undefined) ?? "";

export class ApiError extends Error {
  status: number;
  code: string;
  details: Record<string, unknown>;
  correlationId?: string;

  constructor(status: number, code: string, message: string, details: Record<string, unknown> = {},
              correlationId?: string) {
    super(message);
    this.status = status;
    this.code = code;
    this.details = details;
    this.correlationId = correlationId;
  }
}

export type Params = Record<string, string | number | boolean | null | undefined>;

export function qs(params?: Params): string {
  if (!params) return "";
  const parts = Object.entries(params)
    .filter(([, v]) => v !== undefined && v !== null && v !== "")
    .map(([k, v]) => `${encodeURIComponent(k)}=${encodeURIComponent(String(v))}`);
  return parts.length ? `?${parts.join("&")}` : "";
}

export async function parseError(res: Response): Promise<ApiError> {
  let body: unknown = null;
  try {
    body = await res.json();
  } catch {
    /* not JSON */
  }
  const err = (body as { error?: { code?: string; message?: string; details?: Record<string, unknown>;
    correlation_id?: string } } | null)?.error;
  if (err) {
    return new ApiError(res.status, err.code ?? "ERROR", err.message ?? res.statusText, err.details ?? {},
      err.correlation_id ?? res.headers.get("X-Correlation-ID") ?? undefined);
  }
  const detail = (body as { detail?: unknown } | null)?.detail;
  const message = typeof detail === "string" ? detail
    : Array.isArray(detail) ? "The request was not valid." : res.statusText || "Request failed";
  return new ApiError(res.status, res.status === 422 ? "INVALID_REQUEST" : "HTTP_ERROR", message,
    Array.isArray(detail) ? { errors: detail } : {}, res.headers.get("X-Correlation-ID") ?? undefined);
}

async function request<T>(method: string, path: string, body?: unknown, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`${BASE}/api${path}`, {
      method,
      headers: body instanceof FormData ? undefined : body !== undefined ? { "Content-Type": "application/json" }
        : undefined,
      body: body instanceof FormData ? body : body !== undefined ? JSON.stringify(body) : undefined,
      ...init,
    });
  } catch {
    throw new ApiError(0, "NETWORK", "Cannot reach the API server. Is the backend running on port 8000?");
  }
  if (!res.ok) throw await parseError(res);
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

export const api = {
  get: <T>(path: string, params?: Params) => request<T>("GET", path + qs(params)),
  post: <T>(path: string, body?: unknown) => request<T>("POST", path, body ?? {}),
  put: <T>(path: string, body?: unknown) => request<T>("PUT", path, body ?? {}),
  patch: <T>(path: string, body?: unknown) => request<T>("PATCH", path, body ?? {}),
  upload: <T>(path: string, form: FormData) => request<T>("POST", path, form),
};
