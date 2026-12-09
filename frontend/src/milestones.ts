import { api, apiJson } from "./api";

export type MilestoneStatus = "pending" | "done" | "voided";
export type MilestoneInput = "schedule" | "occurred" | "report" | "recommendation";
export type Recommendation = "supports" | "supports_with_conditions" | "does_not_support";

export const RECOMMENDATION_LABELS: Record<Recommendation, string> = {
  supports: "Supports",
  supports_with_conditions: "Supports with conditions",
  does_not_support: "Does not support",
};

export interface Milestone {
  id: string;
  stage: string;
  kind: string;
  label: string;
  input: MilestoneInput;
  status: MilestoneStatus;
  round: number;
  /** In the latest round of its stage. */
  current: boolean;
  due_at: string | null;
  completed_at: string | null;
  completed_by: string | null;
  /** Staff get everything recorded. Institutions get only `date` and `panel_size` of a schedule. */
  data: {
    date?: string;
    panel?: string[];
    panel_size?: number;
    notes?: string | null;
    document_id?: string;
    filename?: string;
    value?: Recommendation;
    rationale?: string;
  };
}

export interface Milestones {
  /** The committee stage the case is in now, if any. */
  stage: "evc_review" | "sac_shc_review" | null;
  round: number | null;
  template_version: number | null;
  items: Milestone[];
  missing: string[];
  complete: boolean;
  next_kind: string | null;
}

export const fetchMilestones = (applicationId: string) =>
  api<Milestones>(`/applications/${applicationId}/milestones`);

export const recordMilestone = (applicationId: string, kind: string, body: Record<string, unknown>) =>
  apiJson<Milestones>(`/applications/${applicationId}/milestones/${kind}`, "POST", body);

export function uploadReport(applicationId: string, file: File, notes?: string) {
  const form = new FormData();
  form.append("file", file);
  if (notes) form.append("notes", notes);
  return api<Milestones>(`/applications/${applicationId}/milestones/report_uploaded`, {
    method: "POST",
    body: form,
  });
}

/** What each committee stage is called on screen. */
export const STAGE_TITLES: Record<string, string> = {
  evc_review: "Expert visit",
  sac_shc_review: "Committee hearing",
};

/** The milestones of the case's current stage, in order. */
export const currentItems = (m: Milestones | undefined) =>
  m?.stage ? m.items.filter((i) => i.current && i.stage === m.stage) : [];

/** The most recent recommendation anyone recorded, from any stage (advisory only). */
export const latestRecommendation = (m: Milestones | undefined) =>
  [...(m?.items ?? [])]
    .filter((i) => i.kind === "recommendation" && i.status === "done")
    .sort((a, b) => (a.completed_at ?? "").localeCompare(b.completed_at ?? ""))
    .at(-1);
