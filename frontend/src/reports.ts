import { api, ApiError, tokenStore } from "./api";

export interface ReportFilters {
  state?: string;
  status?: string;
  route?: string;
  date_from?: string;
  date_to?: string;
}

export interface Summary {
  applications: number;
  by_route: { route: string; label: string; count: number }[];
  stage_times: { stage: string; label: string; average_days: number; cases: number }[];
  overdue_milestone_count: number;
  overdue_milestones: {
    application_id: string;
    reference: string;
    institution_name: string;
    label: string;
    due_at: string;
    days_overdue: number;
  }[];
  sla_breaches: { total: number; open: number };
  notification_failures: { failed: number; dead: number } | null;
  state: string | null;
}

export interface AuditEntry {
  id: string;
  at: string;
  event_type: string;
  application_id: string | null;
  reference: string | null;
  actor: string;
  actor_role: string | null;
  from_status: string | null;
  to_status: string | null;
  detail: Record<string, unknown>;
}

export interface AuditPage {
  items: AuditEntry[];
  total: number;
  limit: number;
  offset: number;
  event_types: string[];
}

const query = (params: Record<string, string | number | undefined>) => {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== "") q.set(k, String(v));
  const s = q.toString();
  return s ? `?${s}` : "";
};

export const fetchSummary = (f: ReportFilters) => api<Summary>(`/reports/summary${query({ ...f })}`);
export const fetchAuditLog = (p: Record<string, string | number | undefined>) =>
  api<AuditPage>(`/reports/audit-log${query(p)}`);

export interface IntegrityResult {
  intact: boolean;
  checked?: number;
  events?: number;
  chains?: number;
  broken: {
    event_id?: string;
    application_id?: string | null;
    seq: number;
    expected: string;
    stored: string;
  } | null;
  documents?: { checked: number; mismatched: { id: string; filename: string }[] };
}

export const verifyAudit = (applicationId?: string) =>
  api<IntegrityResult>(`/reports/audit/verify${query({ application_id: applicationId })}`);

/** Download a CSV or zip through an authenticated request (a plain link can't send the token). */
export async function downloadReport(path: string, params: Record<string, string | undefined>): Promise<number> {
  const res = await fetch(`/api/reports/${path}${query(params)}`, {
    headers: { Authorization: `Bearer ${tokenStore.get() ?? ""}` },
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new ApiError(res.status, typeof body.detail === "string" ? body.detail : res.statusText);
  }
  const blob = await res.blob();
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = /filename="([^"]+)"/.exec(res.headers.get("content-disposition") ?? "")?.[1] ?? path;
  link.click();
  URL.revokeObjectURL(link.href);
  return Number(res.headers.get("x-row-count") ?? 0);
}

export interface LeaseRisk {
  application_id: string;
  reference: string;
  institution: string;
  aicte_id: string | null;
  programme: string | null;
  lease_expiry: string | null;
  course_years: number | null;
  last_safe_admission: string | null;
  days_remaining: number | null;
  tier: string;
}

export const fetchLeaseRisk = (f: ReportFilters) =>
  api<LeaseRisk[]>(`/reports/lease-risk${query({ ...f })}`);
