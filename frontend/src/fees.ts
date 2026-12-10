import { api, apiJson, query } from "./api";
import type { ReportFilters } from "./reports";

// Every amount is integer paise and illustrative, not AICTE's fee schedule.
export type FeeKind =
  | "fee_due"
  | "payment_received"
  | "refund"
  | "deposit_held"
  | "deposit_released"
  | "adjustment";

export interface FeeSummary {
  status: "none" | "due" | "paid" | "overpaid";
  due_paise: number;
  paid_paise: number;
  outstanding_paise: number;
  deposit_held_paise: number;
  flags: { overdue: boolean; refund_pending: boolean; audit_mismatch: boolean };
}

export interface FeeEntry {
  id: string;
  seq: number;
  kind: FeeKind;
  amount_paise: number;
  reference: string | null;
  schedule_code: string | null;
  schedule_version: number | null;
  reason: string | null;
  actor: string | null;
  created_at: string;
  running_outstanding_paise?: number;
  running_deposit_paise?: number;
}

export interface FeeLedger {
  summary: FeeSummary;
  entries: FeeEntry[];
  can_pay: boolean;
  norm_note: string | null;
  disclaimer: string;
}

export interface FeeReportRow extends FeeSummary {
  application_id: string;
  reference: string;
  institution: string;
  aicte_id: string | null;
}

export const fetchFees = (applicationId: string) =>
  api<FeeLedger>(`/applications/${applicationId}/fees`);

/** The server prices the payment; the key makes a repeated click return the same payment. */
export const payFee = (applicationId: string, key: string) =>
  api<FeeEntry>(`/applications/${applicationId}/fees/pay`, {
    method: "POST",
    headers: { "Idempotency-Key": key },
  });

export const recordFeeEntry = (
  applicationId: string,
  body: { kind: Exclude<FeeKind, "fee_due" | "deposit_held">; amount_paise: number; reference?: string; reason: string },
) => apiJson<FeeEntry>(`/applications/${applicationId}/fees/entries`, "POST", body);

export const fetchFeeReport = (f: ReportFilters, mismatchesOnly = false) =>
  api<{ disclaimer: string; cases: FeeReportRow[] }>(
    `/reports/fees${query({ ...f, mismatches: mismatchesOnly ? "true" : undefined })}`,
  );
