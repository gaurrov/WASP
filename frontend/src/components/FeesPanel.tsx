import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import type { ApplicationDetail } from "../applications";
import { useAuth } from "../auth";
import { fetchFees, payFee, recordFeeEntry, type FeeKind, type FeeLedger } from "../fees";
import { useInvalidateCase } from "./WorkflowPanel";
import { Button, ErrorText, Field, Notice, Panel, Pill, formatDate, formatINR, inputClass, type Tone } from "./ui";

const KIND: Record<FeeKind, string> = {
  fee_due: "Fee raised",
  payment_received: "Payment received",
  refund: "Refund",
  deposit_held: "Deposit held",
  deposit_released: "Deposit released",
  adjustment: "Adjustment",
};

const ADMIN_KINDS = ["payment_received", "refund", "deposit_released", "adjustment"] as const;
type AdminKind = (typeof ADMIN_KINDS)[number];
const MAX_PAISE = 10 ** 12; // matches the server limit in api/fees.py

/** Rupees as typed (up to two decimals, optionally negative) to integer paise, or null. */
export function toPaise(text: string): number | null {
  const match = /^(-?)(\d+)(?:\.(\d{1,2}))?$/.exec(text.trim());
  if (!match) return null;
  const [, sign, whole, fraction = ""] = match;
  const paise = Number(whole) * 100 + Number(fraction.padEnd(2, "0"));
  return sign ? -paise : paise;
}

function statusPill(ledger: FeeLedger) {
  const { summary } = ledger;
  const tone: Tone =
    summary.status === "paid" ? "pass" : summary.status === "overpaid" ? "fail" : summary.flags.overdue ? "fail" : summary.status === "due" ? "review" : "neutral";
  const label =
    summary.status === "none" ? "No fee raised"
    : summary.status === "paid" ? "Paid in full"
    : summary.status === "overpaid" ? "Overpaid"
    : summary.flags.overdue ? "Overdue"
    : "Payment due";
  return <Pill tone={tone}>{label}</Pill>;
}

/** The fee ledger of a case. Amounts are illustrative and never decide the application. */
export default function FeesPanel({ app }: { app: ApplicationDetail }) {
  const { user } = useAuth();
  const queryClient = useQueryClient();
  const invalidate = useInvalidateCase(app.id);
  // A double click reuses the same key; a successful payment rotates it for the next one.
  const [payKey, setPayKey] = useState(() => crypto.randomUUID());
  const [kind, setKind] = useState<AdminKind>("payment_received");
  const [amount, setAmount] = useState("");
  const [reference, setReference] = useState("");
  const [reason, setReason] = useState("");
  const [error, setError] = useState<string | null>(null);

  const { data: ledger } = useQuery({ queryKey: ["fees", app.id], queryFn: () => fetchFees(app.id) });

  const refresh = () => {
    queryClient.invalidateQueries({ queryKey: ["fees", app.id] });
    invalidate();
  };

  const pay = useMutation({
    mutationFn: () => payFee(app.id, payKey),
    onSuccess: () => {
      setError(null);
      setPayKey(crypto.randomUUID());
      refresh();
    },
    onError: (e) => setError(e.message),
  });

  const record = useMutation({
    mutationFn: (paise: number) =>
      recordFeeEntry(app.id, { kind, amount_paise: paise, reference: reference || undefined, reason }),
    onSuccess: () => {
      setError(null);
      setAmount("");
      setReference("");
      setReason("");
      refresh();
    },
    onError: (e) => setError(e.message),
  });

  const submitEntry = (event: FormEvent) => {
    event.preventDefault();
    const paise = toPaise(amount);
    if (paise === null || paise === 0 || (kind !== "adjustment" && paise < 0)) {
      setError("Enter an amount in rupees, up to two decimals (a negative only for an adjustment).");
      return;
    }
    if (Math.abs(paise) > MAX_PAISE) {
      setError("That amount is above the largest amount the ledger accepts.");
      return;
    }
    if (reason.trim().length < 5) {
      setError("Give a reason of at least 5 characters.");
      return;
    }
    record.mutate(paise);
  };

  if (!ledger) return null;
  const { summary } = ledger;

  return (
    <Panel title="Fees and deposit (illustrative)" className="mb-8">
      <div className="space-y-4 px-5 py-4">
        <Notice tone="info" title={ILLUSTRATIVE}>
          {noticeText(ledger.disclaimer, ledger.norm_note)}
        </Notice>

        <div className="flex flex-wrap items-center gap-3">
          {statusPill(ledger)}
          {summary.flags.refund_pending && <Pill tone="fail">Refund pending</Pill>}
          {summary.flags.audit_mismatch && <Pill tone="fail">Ledger does not match the audit trail</Pill>}
        </div>

        <dl className="grid grid-cols-2 gap-3 text-sm sm:grid-cols-4">
          <div><dt className="text-muted">Due</dt><dd className="font-bold tabular-nums">{formatINR(summary.due_paise)}</dd></div>
          <div><dt className="text-muted">Paid</dt><dd className="font-bold tabular-nums">{formatINR(summary.paid_paise)}</dd></div>
          <div><dt className="text-muted">Outstanding</dt><dd className="font-bold tabular-nums">{formatINR(summary.outstanding_paise)}</dd></div>
          <div><dt className="text-muted">Deposit held</dt><dd className="font-bold tabular-nums">{formatINR(summary.deposit_held_paise)}</dd></div>
        </dl>

        {ledger.can_pay && (
          <div>
            <Button variant="primary" onClick={() => pay.mutate()} disabled={pay.isPending}>
              Pay {formatINR(summary.outstanding_paise)} (mock)
            </Button>
            <p className="mt-2 text-[13px] text-muted">Mock payment: no money moves.</p>
          </div>
        )}

        {ledger.entries.length > 0 && (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="text-muted">
                <tr>
                  <th className="py-2 pr-3 font-medium">Date</th>
                  <th className="py-2 pr-3 font-medium">Entry</th>
                  <th className="py-2 pr-3 text-right font-medium">Amount</th>
                  <th className="py-2 pr-3 text-right font-medium">Balance</th>
                  <th className="py-2 pr-3 font-medium">Reference</th>
                  <th className="py-2 font-medium">Reason</th>
                </tr>
              </thead>
              <tbody className="divide-y">
                {ledger.entries.map((e) => (
                  <tr key={e.id}>
                    <td className="py-2 pr-3 whitespace-nowrap">{formatDate(e.created_at)}</td>
                    <td className="py-2 pr-3">{KIND[e.kind]}</td>
                    <td className="py-2 pr-3 text-right tabular-nums">{formatINR(e.amount_paise)}</td>
                    <td className="py-2 pr-3 text-right tabular-nums">{formatINR(e.running_outstanding_paise ?? 0)}</td>
                    <td className="py-2 pr-3 font-mono text-xs">{e.reference ?? "—"}</td>
                    <td className="py-2">{e.reason ?? "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        {user?.role === "admin" && (
          <form onSubmit={submitEntry} className="grid gap-3 border-t pt-4 sm:grid-cols-2">
            <Field label="Entry">
              <select className={inputClass} value={kind} onChange={(e) => setKind(e.target.value as AdminKind)}>
                {ADMIN_KINDS.map((k) => (
                  <option key={k} value={k}>{KIND[k]}</option>
                ))}
              </select>
            </Field>
            <Field label="Amount (rupees)" hint="Up to two decimals. A negative only for an adjustment.">
              <input className={inputClass} inputMode="decimal" value={amount} onChange={(e) => setAmount(e.target.value)} />
            </Field>
            <Field label="Reference (optional)">
              <input className={inputClass} maxLength={64} value={reference} onChange={(e) => setReference(e.target.value)} />
            </Field>
            <Field label="Reason">
              <input className={inputClass} maxLength={500} value={reason} onChange={(e) => setReason(e.target.value)} />
            </Field>
            <div className="sm:col-span-2">
              <Button type="submit" disabled={record.isPending}>Record entry</Button>
            </div>
          </form>
        )}

        {error && <ErrorText>{error}</ErrorText>}
      </div>
    </Panel>
  );
}

const ILLUSTRATIVE = "Illustrative amounts, not AICTE's fee schedule";

/** The disclaimer and schedule note both open with the headline; say each sentence once. */
function noticeText(...parts: (string | null)[]): string {
  const seen = new Set([`${ILLUSTRATIVE}.`]);
  return parts
    .flatMap((p) => (p ?? "").split(/(?<=\.)\s+/))
    .map((t) => t.trim())
    .filter((t) => t && !seen.has(t) && seen.add(t))
    .join(" ");
}
