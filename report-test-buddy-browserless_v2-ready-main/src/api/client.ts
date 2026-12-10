export class ApiError extends Error {
  status: number;
  code: string;
  body: Record<string, unknown> | null;

  constructor(status: number, code: string, body: Record<string, unknown> | null = null) {
    super(code);
    this.status = status;
    this.code = code;
    this.body = body;
  }
}

type ApiOptions = RequestInit & { json?: unknown };

export async function apiFetch<T = unknown>(path: string, options: ApiOptions = {}): Promise<T> {
  const method = (options.method || "GET").toUpperCase();
  const headers = new Headers(options.headers || {});
  if (options.json !== undefined) {
    headers.set("Content-Type", "application/json");
  }
  if (method !== "GET" && method !== "HEAD" && method !== "OPTIONS") {
    headers.set("X-RTB-Request", "1");
  }

  const res = await fetch(path, {
    ...options,
    method,
    headers,
    credentials: "include",
    body: options.json !== undefined ? JSON.stringify(options.json) : options.body,
  });

  if (res.status === 204) {
    return undefined as T;
  }

  const text = await res.text();
  let body: unknown = null;
  if (text) {
    try {
      body = JSON.parse(text);
    } catch {
      body = { error: text };
    }
  }

  if (!res.ok) {
    const obj =
      body && typeof body === "object" ? (body as Record<string, unknown>) : null;
    const code =
      obj && "error" in obj ? String(obj.error) : `http_${res.status}`;
    throw new ApiError(res.status, code, obj);
  }

  return body as T;
}
