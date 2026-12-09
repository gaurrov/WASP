import { api } from "./api";
import type { ApplicationStatus, OwnerRole, WorkflowRoute } from "./applications";

/** Who holds the case. The name is set for staff only, and only when a person holds it. */
export interface OwnerView {
  role: OwnerRole;
  name: string | null;
}

export interface NextAction {
  owner: OwnerView;
  /** act: it is this viewer's turn. wait: someone else's. done: nothing more to do. */
  kind: "act" | "wait" | "done";
  action: string;
  detail: string;
  due_at: string | null;
  blocking: string[];
}

export interface MilestoneStep {
  kind: string;
  label: string;
  state: "done" | "current" | "overdue" | "pending";
  due_at: string | null;
  completed_at: string | null;
  date: string | null;
}

export interface StageStep {
  key: string;
  label: string;
  state: "done" | "current" | "upcoming";
  entered_at: string | null;
  owner_role: OwnerRole;
  note: string | null;
  milestones: MilestoneStep[];
}

export interface Journey {
  route: WorkflowRoute;
  route_label: string;
  current: string;
  owner: OwnerView;
  stages: StageStep[];
}

export interface Validity {
  document_id: string;
  doc_type: string;
  label: string;
  filename: string;
  status: "valid" | "expiring" | "expired" | "unreadable";
  valid_until: string | null;
  days_remaining: number | null;
  fact_id: string | null;
  page: number | null;
  read_as: string | null;
  note: string;
}

export interface TaskItem {
  application_id: string;
  application_label: string;
  institution_name: string;
  status: ApplicationStatus;
  action: string;
  detail: string;
  owner: OwnerView;
  due_at: string | null;
  link: string;
}

export interface TaskGroup {
  key: "overdue" | "due_this_week" | "later" | "waiting_on_others";
  label: string;
  items: TaskItem[];
}

export interface PendingTasks {
  view: "staff" | "institution";
  groups: TaskGroup[];
}

export const fetchNextAction = (id: string) => api<NextAction>(`/applications/${id}/next-action`);
export const fetchJourney = (id: string) => api<Journey>(`/applications/${id}/journey`);
export const fetchValidity = (id: string) => api<Validity[]>(`/applications/${id}/document-validity`);
export const fetchPendingTasks = () => api<PendingTasks>("/pending-tasks");
