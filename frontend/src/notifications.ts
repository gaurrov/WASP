import { api, apiJson } from "./api";

export interface AppNotification {
  id: string;
  kind: string;
  title: string;
  body: string;
  link: string | null;
  application_id: string | null;
  created_at: string;
  read_at: string | null;
}

export type DeliveryStatus = "pending" | "sent" | "failed" | "dead";

export interface Delivery {
  id: string;
  channel: string;
  status: DeliveryStatus;
  attempts: number;
  next_attempt_at: string | null;
  last_error: string | null;
  sent_at: string | null;
  created_at: string;
  notification_title: string;
  notification_kind: string;
  recipient: string;
  subject: string;
  body: string;
}

export interface Outbox {
  counts: Record<DeliveryStatus, number>;
  backlog: number;
  max_attempts: number;
  channels: string[];
  dev_mailbox_in_use: boolean;
  outage_simulated: boolean;
  can_simulate_outage: boolean;
  problems: Delivery[];
  mailbox: Delivery[];
  skipped: { kind: string; title: string; reason: string; application_id: string | null; created_at: string }[];
}

export const fetchNotifications = (unread = false) =>
  api<AppNotification[]>(`/notifications?limit=100${unread ? "&unread=true" : ""}`);
export const fetchUnreadCount = () => api<{ unread: number }>("/notifications/unread-count");
export const markRead = (id: string) => api<AppNotification>(`/notifications/${id}/read`, { method: "POST" });
export const markAllRead = () => api<{ marked: number }>("/notifications/read-all", { method: "POST" });
export const fetchOutbox = () => api<Outbox>("/notifications/outbox");
export const retryDelivery = (id: string) =>
  api<Delivery>(`/notifications/deliveries/${id}/retry`, { method: "POST" });
export const attemptDelivery = (id: string) =>
  api<Delivery>(`/notifications/deliveries/${id}/attempt`, { method: "POST" });
export const setMailboxOutage = (broken: boolean) =>
  apiJson<{ outage_simulated: boolean }>("/notifications/dev-mailbox/outage", "POST", { broken });

export interface IntegrationStatus {
  adapter: string;
  label: string;
  mode: string;
  configured: boolean;
  last_call: { at: string; op: string; outcome: string; error: string | null } | null;
}

export interface Integrations {
  adapters: IntegrationStatus[];
  notice: string;
}

export const fetchIntegrations = () => api<Integrations>("/integrations/status");
