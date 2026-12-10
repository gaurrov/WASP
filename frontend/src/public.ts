// The public verification portal's API. No sign-in: these calls never send the staff token.

export interface PublicApproval {
  application_type: string;
  programme: string | null;
  academic_year: string;
  approved_on: string | null;
  with_conditions: boolean;
}

export interface PublicInstitution {
  name: string;
  aicte_id: string;
  city: string | null;
  state: string | null;
  approvals: PublicApproval[];
}

export interface PublicPage {
  items: PublicInstitution[];
  total: number;
  limit: number;
  offset: number;
  disclaimer: string;
}

export interface PublicTrack {
  stage: string;
  stage_index: number;
  stages: string[];
  last_updated: string;
  disclaimer: string;
}

export interface PublicStats {
  approved_institutions: number;
  by_state: { state: string; institutions: number }[];
  disclaimer: string;
}

export const DISCLAIMER = "Demonstration data from WASP. This is not an official AICTE record.";

export class PublicError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

async function get<T>(path: string, params: Record<string, string | number | undefined> = {}): Promise<T> {
  const query = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== "") query.set(k, String(v));
  const qs = query.toString();
  const res = await fetch(`/api/public/${path}${qs ? `?${qs}` : ""}`);
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new PublicError(res.status, typeof body.detail === "string" ? body.detail : "Something went wrong.");
  }
  return res.json() as Promise<T>;
}

export const searchInstitutions = (p: { q?: string; state?: string; offset?: number; limit?: number }) =>
  get<PublicPage>("institutions", p);
export const fetchPublicInstitution = (aicteId: string) =>
  get<{ institution: PublicInstitution; disclaimer: string }>(`institutions/${encodeURIComponent(aicteId)}`);
export const trackCase = (reference: string, aicteId: string) =>
  get<PublicTrack>("track", { reference, aicte_id: aicteId });
export const fetchPublicStats = () => get<PublicStats>("stats");
