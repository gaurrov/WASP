const TOKEN_KEY = "wasp.token";

export type Role = "institution" | "reviewer" | "committee_officer" | "admin" | "competent_authority";

/** Reviewers and admins review findings and recommend; committee officers only work their stage; the competent authority decides. */
export const canReview = (role?: Role) => role === "reviewer" || role === "admin";

export interface User {
  id: string;
  email: string;
  full_name: string;
  role: Role;
  institution_id: string | null;
  region?: string | null;
  mfa_enabled?: boolean;
}

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
    /** The raw FastAPI detail, for structured errors such as panel violations. */
    public detail?: unknown,
  ) {
    super(message);
  }
}

export const tokenStore = {
  get: () => localStorage.getItem(TOKEN_KEY),
  set: (token: string) => localStorage.setItem(TOKEN_KEY, token),
  clear: () => localStorage.removeItem(TOKEN_KEY),
};

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  const token = tokenStore.get();
  if (token) headers.set("Authorization", `Bearer ${token}`);

  const res = await fetch(`/api${path}`, { credentials: "include", ...init, headers });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new ApiError(res.status, errorMessage(body.detail) ?? res.statusText, body.detail);
  }
  if (res.status === 204) return undefined as T;
  return res.json() as Promise<T>;
}

export function apiJson<T>(path: string, method: string, body: unknown): Promise<T> {
  return api<T>(path, {
    method,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

// FastAPI returns a string for HTTPException and a list of issues for validation errors.
function errorMessage(detail: unknown): string | undefined {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail
      .map((d: { loc?: unknown[]; msg?: string }) => `${d.loc?.at(-1) ?? ""}: ${d.msg ?? ""}`)
      .join("; ");
  }
  return undefined;
}

export interface LoginResult {
  mfaRequired: boolean;
  mfaToken?: string;
}

export async function login(email: string, password: string): Promise<LoginResult> {
  // OAuth2 password flow expects form-encoded username/password.
  const form = new URLSearchParams({ username: email, password });
  const res = await api<{ access_token: string; mfa_required?: boolean; mfa_token?: string }>(
    "/auth/login",
    {
      method: "POST",
      body: form,
    },
  );
  if (res.mfa_required && res.mfa_token) {
    return { mfaRequired: true, mfaToken: res.mfa_token };
  }
  tokenStore.set(res.access_token);
  return { mfaRequired: false };
}

export async function verifyMfaChallenge(mfaToken: string, code: string): Promise<void> {
  const res = await apiJson<{ access_token: string }>("/auth/mfa/challenge", "POST", {
    mfa_token: mfaToken,
    code,
  });
  tokenStore.set(res.access_token);
}

export async function logoutApi(): Promise<void> {
  await api("/auth/logout", { method: "POST" }).catch(() => undefined);
}

export const query = (params: Record<string, string | number | undefined>) => {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== "") q.set(k, String(v));
  const s = q.toString();
  return s ? `?${s}` : "";
};
