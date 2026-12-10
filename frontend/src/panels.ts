import { api, apiJson } from "./api";

export interface PanelRules {
  version: number;
  status: string;
  norm_note: string;
}

export interface PlannedMember {
  id: string;
  name: string;
  email: string;
  score: number;
  kept: boolean;
  reasons: {
    region: string;
    same_region: boolean;
    discipline: "exact" | "allied" | "none";
    strength: number;
    load: number;
    max_load: number;
  };
}

export interface Suggestion {
  members: PlannedMember[];
  alternates: PlannedMember[];
  score: number;
  rules_version: number;
  eligible: number;
  eliminated: Record<string, number>;
}

export interface Infeasible {
  eliminated: Record<string, number>;
  eligible: number;
  failures: string[];
}

export interface PlanResult {
  visit_date: string;
  rules: PanelRules;
  suggestion: Suggestion | null;
  infeasible: Infeasible | null;
}

export interface PanelMember {
  expert_id: string;
  name: string;
  email: string;
  status: "active" | "dropped";
  dropped_reason: string | null;
}

export interface PanelView {
  id: string;
  round: number;
  visit_date: string;
  status: string;
  rules_version: number;
  confirmed_at: string | null;
  swapped: string[];
  members: PanelMember[];
}

export interface Expert {
  id: string;
  name: string;
  email: string;
  home_state: string;
  region: string;
  disciplines: string[];
  affiliation_institution_id: string | null;
  coi_institution_ids: string[];
  coi_names: string[];
  blocked: { from: string; to: string; reason: string }[];
  is_active: boolean;
  load_this_month: number;
}

export interface ExpertInput {
  name?: string;
  email?: string;
  home_state?: string;
  disciplines?: string[];
  affiliation_institution_id?: string | null;
  coi_institution_ids?: string[];
  coi_names?: string[];
  blocked?: { from: string; to: string; reason: string }[];
  is_active?: boolean;
}

export interface ConfirmInput {
  visit_date: string;
  expert_ids: string[];
  notes?: string | null;
}

/** Reasons in the order the solver counts them; the labels are what the officer reads. */
export const ELIMINATED_LABELS: Record<string, string> = {
  inactive: "Inactive",
  same_institution: "Works at this institution",
  declared_coi: "Declared conflict of interest",
  unavailable: "Unavailable on the visit date",
  at_load_limit: "At the monthly visit limit",
  excluded: "Left out by the officer",
};

export const suggestPanel = (
  appId: string,
  body: { visit_date: string; keep?: string[]; exclude?: string[] },
) => apiJson<PlanResult>(`/applications/${appId}/panel/suggest`, "POST", body);

export const confirmPanel = (appId: string, body: ConfirmInput) =>
  apiJson<PanelView>(`/applications/${appId}/panel/confirm`, "POST", body);

export const dropMember = (appId: string, expertId: string, reason: string) =>
  apiJson<PlanResult>(`/applications/${appId}/panel/members/${expertId}/drop`, "POST", { reason });

export const fetchPanel = (appId: string) =>
  api<{ panel: PanelView | null }>(`/applications/${appId}/panel`);

export const fetchExperts = (params: { q?: string; region?: string } = {}) => {
  const qs = new URLSearchParams(Object.entries(params).filter(([, v]) => v) as [string, string][]);
  return api<Expert[]>(`/experts${qs.size ? `?${qs}` : ""}`);
};

export const saveExpert = (id: string | null, body: ExpertInput) =>
  id ? apiJson<Expert>(`/experts/${id}`, "PATCH", body) : apiJson<Expert>("/experts", "POST", body);
