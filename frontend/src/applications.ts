import { api, apiJson, query, tokenStore } from "./api";

export type WorkflowRoute = "scrutiny_only" | "scrutiny_evc" | "evc_sac_shc";

export const ROUTE_LABELS: Record<WorkflowRoute, string> = {
  scrutiny_only: "Scrutiny only",
  scrutiny_evc: "Scrutiny and EVC",
  evc_sac_shc: "Scrutiny, EVC and SAC/SHC",
};

export type ApplicationStatus =
  | "draft"
  | "submitted"
  | "processing"
  | "needs_review"
  | "evc_review"
  | "sac_shc_review"
  | "clarification_requested"
  | "ready_for_decision"
  | "approved"
  | "rejected"
  | "appeal_filed"
  | "closed";

export interface ChecklistItem {
  doc_type: string;
  label: string;
  required: boolean;
  multiple: boolean;
}

export interface ApplicationType {
  code: string;
  label: string;
  description: string;
  checklist: ChecklistItem[];
  declares: string[];
}

export interface DeclaredValues {
  programme: string;
  sanctioned_intake: number;
  faculty_count: number;
  accredited?: boolean;
  nsws_id?: string;
}

export interface DocumentInfo {
  id: string;
  doc_type: string;
  filename: string;
  mime_type: string;
  sha256: string;
  page_count: number | null;
  version: number;
  supersedes_id: string | null;
  processing_status: ProcessingStatus;
  processing_error: string | null;
  detected_doc_type: string | null;
  detection_confidence: number | null;
  ocr_used: boolean | null;
  /** Where a file came from, e.g. a mock DigiLocker fetch. Null for uploads. */
  source: string | null;
  created_at: string;
  fact_count: number;
  low_confidence_count: number;
}

export type ProcessingStatus = "pending" | "processing" | "done" | "failed";

export interface Fact {
  id: string;
  field_name: string;
  value: unknown;
  raw_text: string | null;
  confidence: number;
  low_confidence: boolean;
  page: number | null;
  bbox: [number, number, number, number] | null;
  extractor: string;
}

export interface DocumentDetail {
  id: string;
  application_id: string;
  doc_type: string;
  filename: string;
  mime_type: string;
  version: number;
  processing_status: ProcessingStatus;
  processing_error: string | null;
  processed_at: string | null;
  detected_doc_type: string | null;
  detection_confidence: number | null;
  type_mismatch: boolean;
  ocr_used: boolean | null;
  pages: { number: number; width: number; height: number; ocr: boolean }[];
  facts: Fact[];
}

export interface RoutingInfo {
  rule_code: string | null;
  version: number | null;
  reason: string;
  derived_at: string | null;
  /** An administrator changed the route. Who and why are shown to staff only. */
  overridden: boolean;
  overridden_by: string | null;
  overridden_by_name: string | null;
  override_reason: string | null;
  provisional: boolean;
  norm_note: string | null;
}

export type OwnerRole =
  | "institution"
  | "reviewer"
  | "committee_officer"
  | "competent_authority"
  | "system"
  | "none";

/** Whose turn it is. The person is set only for staff, and only when someone holds the case. */
export interface Owner {
  role: OwnerRole;
  user_id: string | null;
  name: string | null;
}

/** The person holding the case. Staff only, and only when someone does. */
export interface Assignee {
  user_id: string;
  name: string;
  role: "reviewer" | "committee_officer" | "admin" | "competent_authority";
}

export interface ApplicationSummary {
  id: string;
  institution_id: string;
  institution_name: string;
  application_type: string;
  application_type_label: string;
  academic_year: string;
  workflow_route: WorkflowRoute;
  /** Null for applications created before automatic routing. */
  routing: RoutingInfo | null;
  owner: Owner;
  assigned_to: Assignee | null;
  status: ApplicationStatus;
  submitted_at: string | null;
  created_at: string;
  document_count: number;
}

export interface ApplicationDetail extends ApplicationSummary {
  declared: DeclaredValues;
  documents: DocumentInfo[];
  checklist: (ChecklistItem & { document_count: number; satisfied: boolean })[];
  missing_required: string[];
}

export const EDITABLE: ApplicationStatus[] = ["draft", "clarification_requested"];

export interface AIBrief {
  reviewer_brief: string;
  clarification_draft: string;
}

export const fetchAIBrief = (id: string) => api<AIBrief>(`/applications/${id}/ai-brief`);

export const fetchApplicationTypes = () => api<ApplicationType[]>("/application-types");
export const fetchApplications = () => api<ApplicationSummary[]>("/applications");
export const fetchApplication = (id: string) => api<ApplicationDetail>(`/applications/${id}`);

export interface StateStats {
  state: string;
  total: number;
  pending: number;
  approved: number;
  rejected: number;
  oldest_pending_days: number | null;
}

export interface RegionStats extends Omit<StateStats, "state"> {
  code: string;
  name: string;
  office: string | null;
  states: StateStats[];
}

export interface Analytics {
  total_submitted: number;
  pending_count: number;
  by_stage: Record<string, number>;
  by_route: Record<string, number>;
  ageing_buckets: { bucket: string; count: number }[];
  by_region: RegionStats[];
  regions_version: number;
  regions_provisional: boolean;
  regions_note: string;
}

export const fetchAnalytics = () => api<Analytics>("/applications/analytics");

export const createApplication = (body: {
  application_type: string;
  academic_year: string;
  declared: DeclaredValues;
}) => apiJson<ApplicationDetail>("/applications", "POST", body);

// --- Routing ----------------------------------------------------------------------------

export interface RoutePreview {
  route: WorkflowRoute;
  stages: ApplicationStatus[];
  rule_code: string | null;
  version: number | null;
  reason: string;
  provisional: boolean;
  norm_note: string;
}

export const previewRoute = (body: {
  application_type: string;
  academic_year?: string;
  declared: {
    programme?: string;
    sanctioned_intake?: number;
    faculty_count?: number;
    accredited?: boolean;
  };
}) => apiJson<RoutePreview>("/routing/preview", "POST", body);

export const overrideRoute = (id: string, body: { route: WorkflowRoute; reason: string }) =>
  apiJson<ApplicationDetail>(`/applications/${id}/route`, "POST", body);

export interface RoutingRule {
  code: string;
  version: number;
  status: string;
  priority: number;
  application_type: string;
  conditions: string[];
  states: string[];
  route: WorkflowRoute;
  reason: string;
  provisional: boolean;
  norm_note: string;
}

export const fetchRoutingRules = () => api<RoutingRule[]>("/routing/rules");

// --- Queues and assignment ---------------------------------------------------------------

export interface QueueItem extends ApplicationSummary {
  due_at: string | null;
  waiting_since: string;
}

export interface QueueGroup {
  key: string;
  label: string;
  items: QueueItem[];
}

export interface Queues {
  view: "staff" | "institution";
  groups: QueueGroup[];
}

export interface StaffUser {
  id: string;
  full_name: string;
  role: "reviewer" | "committee_officer" | "admin" | "competent_authority";
}

export const fetchQueues = (params: { state?: string; region?: string } = {}) =>
  api<Queues>(`/queues${query(params)}`);
export const fetchStaff = () => api<StaffUser[]>("/users");
export const claimCase = (id: string) =>
  api<ApplicationSummary>(`/applications/${id}/claim`, { method: "POST" });
export const unassignCase = (id: string) =>
  api<ApplicationSummary>(`/applications/${id}/unassign`, { method: "POST" });
export const assignCase = (id: string, userId: string, note?: string) =>
  apiJson<ApplicationSummary>(`/applications/${id}/assign`, "POST", {
    user_id: userId,
    note: note || null,
  });

export const submitApplication = (id: string) =>
  api<ApplicationDetail>(`/applications/${id}/submit`, { method: "POST" });

export function uploadDocument(
  applicationId: string,
  file: File,
  opts: { docType?: string; replacesId?: string; undertakingId?: string },
) {
  const form = new FormData();
  form.append("file", file);
  if (opts.docType) form.append("doc_type", opts.docType);
  if (opts.replacesId) form.append("replaces_id", opts.replacesId);
  if (opts.undertakingId) form.append("undertaking_id", opts.undertakingId);
  return api<DocumentInfo>(`/applications/${applicationId}/documents`, {
    method: "POST",
    body: form,
  });
}

/** A mock DigiLocker fetch: the server stores the bytes like an upload. */
export const fetchFromDigiLocker = (applicationId: string, uri: string, docType: string) =>
  apiJson<DocumentInfo>(`/applications/${applicationId}/documents/digilocker`, "POST", {
    uri,
    doc_type: docType,
  });

export const deleteDocument = (applicationId: string, documentId: string) =>
  api<void>(`/applications/${applicationId}/documents/${documentId}`, { method: "DELETE" });

export const fetchDocument = (id: string) => api<DocumentDetail>(`/documents/${id}`);

export const reprocessDocument = (id: string) =>
  api<{ status: string }>(`/documents/${id}/reprocess`, { method: "POST" });

export const isProcessing = (status: ProcessingStatus) =>
  status === "pending" || status === "processing";

/** Fetches a rendered page with the bearer token and returns an object URL for <img>. */
export async function fetchPageImage(documentId: string, page: number): Promise<string> {
  const res = await fetch(`/api/documents/${documentId}/pages/${page}.png`, {
    headers: { Authorization: `Bearer ${tokenStore.get()}` },
  });
  if (!res.ok) throw new Error(`Could not render page ${page}`);
  return URL.createObjectURL(await res.blob());
}

export const humanize = (s: string) => s.replaceAll("_", " ").replace(/^./, (c) => c.toUpperCase());

/** Sentence-case text for an enum value, keeping acronyms (EVC, SAC/SHC) intact. */
export const lowerFirst = (s: string) => (/^[A-Z]{2}/.test(s) ? s : s.replace(/^./, (c) => c.toLowerCase()));

/** Opens a file in a new tab. Fetches with the bearer token, since a plain link can't. */
async function openAuthorised(path: string): Promise<void> {
  const tab = window.open("", "_blank"); // open synchronously so popup blockers allow it
  const res = await fetch(`/api/${path}`, {
    headers: { Authorization: `Bearer ${tokenStore.get()}` },
  });
  if (!res.ok || !tab) {
    tab?.close();
    throw new Error("Could not open document");
  }
  tab.location.href = URL.createObjectURL(await res.blob());
}

export const openDocument = (documentId: string) => openAuthorised(`documents/${documentId}/content`);

/** The approval order PDF (mock layout, not an official record). */
export const openApprovalOrder = (applicationId: string) =>
  openAuthorised(`applications/${applicationId}/approval-order.pdf`);

/** Mock eSign of an approved decision. Records a signature; never changes the status. */
export const signApprovalOrder = (applicationId: string) =>
  api<{ esign: NonNullable<Workflow["decision"]>["esign"] }>(
    `/applications/${applicationId}/approval-order/esign`,
    { method: "POST" },
  );

// --- Findings ---------------------------------------------------------------------------

export type FindingStatus =
  | "pass"
  | "fail"
  | "needs_review"
  | "not_applicable"
  | "unable_to_determine";
export type Severity = "info" | "low" | "medium" | "high" | "critical";

export interface Citation {
  chunk_id: string;
  source_title: string;
  source_version: string;
  section: string | null;
  heading: string | null;
  page: number | null;
  text: string;
  verified: boolean;
}

export interface Evidence {
  fact_id: string;
  document_id: string;
  filename: string;
  field_name: string;
  value: unknown;
  raw_text: string | null;
  confidence: number;
  low_confidence: boolean;
  page: number | null;
}

export interface Finding {
  id: string;
  status: FindingStatus;
  severity: Severity;
  reason: string;
  details: Record<string, unknown>;
  provisional: boolean;
  created_at: string;
  rule: {
    id: string;
    code: string;
    version: number;
    title: string;
    internal: boolean;
    status: RuleStatus;
    norm_note: string | null;
    source_section: string | null;
    source_page: number | null;
  };
  evidence: Evidence[];
  citations: Citation[];
  review: { outcome: "confirm" | "override"; comment: string | null; reviewer: string; created_at: string } | null;
}

export const fetchFindings = (applicationId: string) =>
  api<Finding[]>(`/applications/${applicationId}/findings`);

export const reevaluate = (applicationId: string) =>
  api<{ status: string }>(`/applications/${applicationId}/evaluate`, { method: "POST" });

// --- Rules and regulatory sources -------------------------------------------------------

export type RuleStatus = "draft" | "reviewed" | "approved" | "retired" | "proposed" | "rejected";

export interface Rule {
  id: string;
  rule_code: string;
  version: number;
  title: string;
  evaluator: string;
  severity: Severity;
  internal: boolean;
  status: RuleStatus;
  params: Record<string, unknown>;
  citation_query: string | null;
  norm_note: string | null;
  source_id: string | null;
  source_section: string | null;
  source_page: number | null;
  based_on_id: string | null;
  proposed_by: string | null;
  proposed_at: string | null;
  change_reason: string | null;
  decided_by: string | null;
  decided_at: string | null;
  decision_reason: string | null;
}

export interface RuleProposal {
  title?: string;
  severity?: Severity;
  norm_note?: string;
  params?: Record<string, unknown>;
  reason: string;
}

export interface SimulatedCase {
  application_id: string;
  application_type: string;
  academic_year: string;
  base_status: FindingStatus;
  draft_status: FindingStatus;
  base_reason: string;
  draft_reason: string;
}

export interface Simulation {
  base_version: number;
  proposed_version: number;
  transitions: Record<string, number>;
  truncated: boolean;
  cases: SimulatedCase[];
}

export interface RegulatorySource {
  id: string;
  title: string;
  source_type: string;
  version: string;
  effective_from: string | null;
  effective_to: string | null;
  source_url: string | null;
  ingest_status: ProcessingStatus;
  ingest_error: string | null;
  chunk_count: number;
  created_at: string;
}

export interface SearchHit {
  chunk_id: string;
  source_id: string;
  source_title: string;
  source_version: string;
  section: string | null;
  heading: string | null;
  page: number | null;
  text: string;
  score: number;
  matched_by: string[];
}

export const fetchRules = () => api<Rule[]>("/rules");
export const fetchRuleCandidates = (ruleId: string) =>
  api<SearchHit[]>(`/rules/${ruleId}/candidates`);
export const verifyRule = (ruleId: string, chunkId: string) =>
  apiJson<Rule>(`/rules/${ruleId}/verify`, "POST", { chunk_id: chunkId });
export const proposeRule = (ruleCode: string, body: RuleProposal) =>
  apiJson<Rule>(`/rules/${ruleCode}/proposals`, "POST", body);
export const approveRule = (ruleId: string, reason: string) =>
  apiJson<Rule>(`/rules/${ruleId}/approve`, "POST", { reason });
export const rejectRule = (ruleId: string, reason: string) =>
  apiJson<Rule>(`/rules/${ruleId}/reject`, "POST", { reason });
export const simulateRule = (ruleId: string) => api<Simulation>(`/rules/${ruleId}/simulate`);

export const fetchSources = () => api<RegulatorySource[]>("/regulatory/sources");
export const searchRegulations = (q: string) =>
  api<SearchHit[]>(`/regulatory/search?${new URLSearchParams({ q, k: "8" })}`);

export function uploadSource(file: File, fields: Record<string, string>) {
  const form = new FormData();
  form.append("file", file);
  for (const [k, v] of Object.entries(fields)) if (v) form.append(k, v);
  return api<RegulatorySource>("/regulatory/sources", { method: "POST", body: form });
}

// --- Workflow ---------------------------------------------------------------------------

export interface WorkflowEvent {
  event_type: string;
  from_status: string | null;
  to_status: string | null;
  actor: string | null;
  payload: Record<string, unknown>;
  created_at: string;
}

export interface Workflow {
  started: boolean;
  finished: boolean;
  waiting_for: "extraction" | "reviewer" | "institution" | null;
  workflow_route: WorkflowRoute;
  previous_stage: ApplicationStatus | null;
  next_stage: ApplicationStatus | null;
  round: number;
  rechecked: string[];
  total_rules: number;
  clarification: { message: string; finding_ids: string[]; requested_at: string } | null;
  decision: {
    decision: "approve" | "reject";
    reason: string;
    decided_at: string;
    appeal_until?: string;
    esign?: { mock: true; certificate: { subject: string; serial: string; issuer: string } };
  } | null;
  /** Reviewer advice to the authority. Null for institutions. */
  recommendation: {
    recommendation: "approve" | "reject";
    reason: string;
    source: "reviewer" | "committee";
    /** The committee's own verdict, e.g. supports_with_conditions. */
    value?: string;
  } | null;
  appeal: {
    grounds: string;
    filed_at: string;
    hearing_on: string | null;
    outcome: "uphold" | "overturn" | null;
    reason: string | null;
  } | null;
  unreviewed_findings: number;
  confirmed_deficiencies: number;
  /** Milestones still to record before the committee stage can be advanced (staff only). */
  missing_milestones: string[];
  events: WorkflowEvent[];
}

export const fetchWorkflow = (applicationId: string) =>
  api<Workflow>(`/applications/${applicationId}/workflow`);

export const reviewFinding = (findingId: string, outcome: "confirm" | "override", comment?: string) =>
  apiJson<{ status: string }>(`/findings/${findingId}/review`, "POST", { outcome, comment });

export const requestClarification = (applicationId: string, message: string, findingIds: string[]) =>
  apiJson<{ status: string }>(`/applications/${applicationId}/clarification`, "POST", {
    message,
    finding_ids: findingIds,
  });

export const decideApplication = (
  applicationId: string,
  decision: "approve" | "reject",
  reason: string,
  conditions?: ConditionPayload[],
) =>
  apiJson<{ status: string }>(`/applications/${applicationId}/decision`, "POST", {
    decision,
    reason,
    ...(conditions ? { conditions } : {}),
  });

export interface ConditionPayload {
  text: string;
  category: "faculty" | "infrastructure" | "land" | "documents" | "other";
  due_on: string | null;
  within_days: number | null;
  evidence_doc_type: string;
  severity: "low" | "medium" | "high";
}

export interface Undertaking {
  id: string;
  position: number;
  text: string;
  category: string;
  severity: string;
  evidence_doc_type: string;
  due_at: string;
  state: "open" | "submitted" | "accepted" | "waived" | "overdue";
  submitted_at: string | null;
  reviewed_at: string | null;
  review_note: string | null;
}

export const fetchUndertakings = (applicationId: string) =>
  api<Undertaking[]>(`/applications/${applicationId}/undertakings`);

export const reviewUndertaking = (
  applicationId: string,
  undertakingId: string,
  outcome: "accept" | "reject" | "waive",
  note: string,
) =>
  apiJson<Undertaking>(`/applications/${applicationId}/undertakings/${undertakingId}/review`, "POST", {
    outcome,
    note,
  });

export const recommendApplication = (applicationId: string, recommendation: "approve" | "reject", reason: string) =>
  apiJson<{ status: string }>(`/applications/${applicationId}/recommendation`, "POST", { recommendation, reason });

export const fileAppeal = (applicationId: string, grounds: string) =>
  apiJson<{ status: string }>(`/applications/${applicationId}/appeal`, "POST", { grounds });

export const scheduleAppealHearing = (applicationId: string, hearingOn: string) =>
  apiJson<{ status: string }>(`/applications/${applicationId}/appeal/hearing`, "POST", { hearing_on: hearingOn });

export const decideAppeal = (applicationId: string, outcome: "uphold" | "overturn", reason: string) =>
  apiJson<{ status: string }>(`/applications/${applicationId}/appeal/decision`, "POST", { outcome, reason });

export const transitionStage = (applicationId: string, action: "advance" | "revert", reason: string) =>
  apiJson<{ status: string }>(`/applications/${applicationId}/stage`, "POST", { action, reason });

// --- Alerts -----------------------------------------------------------------------------

export type AlertStatus =
  | "active"
  | "acknowledged"
  | "overdue"
  | "escalated"
  | "resolved"
  | "reopened"
  | "scheduled"
  | "action_pending";

export type AlertTier = "notice" | "warning" | "imminent" | "overdue";

export interface Alert {
  id: string;
  alert_type:
    | "certificate_expiry"
    | "clarification_response"
    | "review_sla"
    | "milestone_due"
    | "evc_visit_upcoming"
    | string;
  audience: "institution" | "reviewer" | "committee";
  severity: Severity;
  status: AlertStatus;
  title: string;
  message: string;
  due_at: string | null;
  details: Record<string, unknown>;
  institution_name: string;
  application_id: string | null;
  application_label: string | null;
  created_at: string;
  acknowledged_at: string | null;
  escalated_at: string | null;
  resolved_at: string | null;
  resolution_note: string | null;
  tier: AlertTier | null;
}

export const fetchAlerts = (
  params: { status?: "open" | "resolved" | "all"; application_id?: string; tier?: AlertTier } = {},
) =>
  api<Alert[]>(`/alerts?${new URLSearchParams(params as Record<string, string>)}`);

export const fetchAlertSummary = () =>
  api<{ open: number; critical: number; high: number }>("/alerts/summary");

export const acknowledgeAlert = (id: string) =>
  api<{ status: string }>(`/alerts/${id}/acknowledge`, { method: "POST" });

export const resolveAlert = (id: string, note: string) =>
  apiJson<{ status: string }>(`/alerts/${id}/resolve`, "POST", { note });

export const runMonitoringScan = (asOf?: string) =>
  apiJson<Record<string, number | string>>("/monitoring/scan", "POST", asOf ? { as_of: asOf } : {});

// A region code from a link is only sent to the API when the staff member's region list has it.
// "unmapped" is always valid, even when no case is in it yet (the list omits empty regions).
export const knownRegion = (code: string | null | undefined, analytics?: Analytics) =>
  !code || code === "unmapped" || (analytics?.by_region.some((r) => r.code === code) ?? false);
