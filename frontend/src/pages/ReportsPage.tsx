import { useQuery } from "@tanstack/react-query";
import { Download } from "lucide-react";
import { useState } from "react";
import {
  fetchAnalytics,
  fetchApplicationTypes,
  fetchStaff,
  knownRegion,
  type StaffUser,
} from "../applications";
import { useAuth } from "../auth";
import Layout from "../components/Layout";
import {
  Button,
  EmptyState,
  ErrorText,
  Field,
  PageHeader,
  Panel,
  Pill,
  formatDate,
  formatDateTime,
  inputClass,
} from "../components/ui";
import { IntegrityCheck } from "../components/WorkflowPanel";
import { fetchFeeReport } from "../fees";
import { Link, useSearchParams } from "react-router";
import {
  downloadReport,
  fetchAuditLog,
  fetchLeaseRisk,
  fetchSummary,
  type LeaseRisk,
  type ReportFilters,
} from "../reports";

const STATUSES = [
  ["needs_review", "Scrutiny"],
  ["clarification_requested", "Clarification requested"],
  ["evc_review", "Expert visit committee"],
  ["sac_shc_review", "Hearing committee"],
  ["ready_for_decision", "Ready for decision"],
  ["approved", "Approved"],
  ["rejected", "Rejected"],
  ["appeal_filed", "Appeal filed"],
  ["closed", "Closed"],
];
const ROUTES = [
  ["scrutiny_only", "Scrutiny only"],
  ["scrutiny_evc", "Scrutiny and expert visit"],
  ["evc_sac_shc", "Expert visit and hearing"],
];
const small = inputClass.replace("h-10", "h-9") + " text-sm";

export default function ReportsPage() {
  const { user } = useAuth();
  // The user's own region is where the page starts. They can widen it to every state.
  // A region or state in the link (from the heatmap) takes precedence.
  const [params] = useSearchParams();
  const linkedRegion = params.get("region") ?? "";
  const [filters, setFilters] = useState<ReportFilters>({
    region: linkedRegion,
    state: params.get("state") ?? (linkedRegion ? "" : (user?.region ?? "")),
  });
  const set = (key: keyof ReportFilters) => (e: { target: { value: string } }) =>
    setFilters((f) => ({ ...f, [key]: e.target.value }));
  const regions = useQuery({ queryKey: ["analytics", "regions"], queryFn: fetchAnalytics });
  const types = useQuery({ queryKey: ["application-types"], queryFn: fetchApplicationTypes });
  const states = [
    ...new Set([
      ...(regions.data?.by_region.flatMap((r) => r.states.map((s) => s.state)) ?? []),
      user?.region ?? "",
    ]),
  ].filter(Boolean);
  // A region the server does not list is dropped before any request, so no raw 422 reaches the page.
  const regionOk = knownRegion(filters.region, regions.data);
  const regionUnknown = !!regions.data && !regionOk;
  const active = regionOk ? filters : { ...filters, region: "" };
  const summary = useQuery({
    queryKey: ["reports", "summary", active],
    queryFn: () => fetchSummary(active),
  });

  return (
    <Layout>
      <PageHeader
        title="Reports"
        description="Where cases spend their time, what is late, and exports you can open in a spreadsheet."
      />
      {regionUnknown && (
        <p className="mb-4 text-sm text-muted">That region isn't recognised; showing all regions.</p>
      )}
      <Panel title="Filters" className="mb-8">
        <div className="grid gap-4 px-5 py-4 sm:grid-cols-2 lg:grid-cols-5">
          <Field label="Region">
            <select
              value={active.region ?? ""}
              onChange={(e) => setFilters((f) => ({ ...f, region: e.target.value, state: "" }))}
              className={small}
            >
              <option value="">All regions</option>
              {regions.data?.by_region.map((r) => (
                <option key={r.code} value={r.code}>
                  {r.name}
                </option>
              ))}
            </select>
          </Field>
          <Field label="State" hint={user?.region ? `Your region is ${user.region}.` : undefined}>
            <select value={filters.state ?? ""} onChange={set("state")} className={small}>
              <option value="">All states</option>
              {states.map((s) => (
                <option key={s}>{s}</option>
              ))}
            </select>
          </Field>
          <Field label="Status">
            <select value={filters.status ?? ""} onChange={set("status")} className={small}>
              <option value="">Any status</option>
              {STATUSES.map(([v, l]) => (
                <option key={v} value={v}>
                  {l}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Route">
            <select value={filters.route ?? ""} onChange={set("route")} className={small}>
              <option value="">Any route</option>
              {ROUTES.map(([v, l]) => (
                <option key={v} value={v}>
                  {l}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Type">
            <select
              value={filters.application_type ?? ""}
              onChange={set("application_type")}
              className={small}
            >
              <option value="">Any type</option>
              {types.data?.map((t) => (
                <option key={t.code} value={t.code}>
                  {t.label}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Submitted from">
            <input type="date" value={filters.date_from ?? ""} onChange={set("date_from")} className={small} />
          </Field>
          <Field label="Submitted to">
            <input type="date" value={filters.date_to ?? ""} onChange={set("date_to")} className={small} />
          </Field>
        </div>
        <Downloads filters={active} />
      </Panel>

      {summary.isLoading && (
        <p className="text-muted" role="status">
          Working out the summary…
        </p>
      )}
      {summary.error && <ErrorText>{summary.error.message}</ErrorText>}
      {summary.data && summary.data.applications === 0 && (
        <EmptyState
          title="No cases match these filters."
          body="Widen the state or the dates. Drafts are never reported."
        />
      )}
      {summary.data && summary.data.applications > 0 && <SummaryView data={summary.data} />}
      {summary.data && summary.data.applications > 0 && <LeaseRiskPanel filters={active} />}
      {summary.data && summary.data.applications > 0 && <FeeReconciliationPanel filters={active} />}
      {user?.role === "admin" && <AuditLog />}
    </Layout>
  );
}

function Downloads({ filters }: { filters: ReportFilters }) {
  const [busy, setBusy] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const run = async (path: string, label: string) => {
    setBusy(path);
    setError(null);
    setMessage(null);
    try {
      const rows = await downloadReport(path, { ...filters });
      setMessage(`${label}: ${rows} ${rows === 1 ? "row" : "rows"} downloaded. The export is recorded in the audit trail.`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "The export failed.");
    } finally {
      setBusy(null);
    }
  };
  return (
    <div className="border-t px-5 py-4">
      <div className="flex flex-wrap gap-2">
        <Button onClick={() => run("applications.csv", "Applications")} disabled={!!busy}>
          <Download size={15} aria-hidden /> Applications (CSV)
        </Button>
        <Button onClick={() => run("alerts.csv", "Alerts")} disabled={!!busy}>
          <Download size={15} aria-hidden /> Alerts (CSV)
        </Button>
        <Button onClick={() => run("undertakings.csv", "Undertakings")} disabled={!!busy}>
          <Download size={15} aria-hidden /> Undertakings (CSV)
        </Button>
        <Button onClick={() => run("lease-risk.csv", "Land lease risk")} disabled={!!busy}>
          <Download size={15} aria-hidden /> Land lease risk (CSV)
        </Button>
        <Button onClick={() => run("fees.csv", "Fees")} disabled={!!busy}>
          <Download size={15} aria-hidden /> Fees (CSV)
        </Button>
      </div>
      <p className="mt-2 text-[13px] text-muted">Files open in Excel with accents intact. Text that looks like a formula is saved as plain text.</p>
      <div aria-live="polite" className="mt-2">
        {message && <p className="text-sm text-pass">{message}</p>}
        {error && <ErrorText>{error}</ErrorText>}
      </div>
    </div>
  );
}

function SummaryView({ data }: { data: NonNullable<ReturnType<typeof useQuery<Awaited<ReturnType<typeof fetchSummary>>>>["data"]> }) {
  const failures = data.notification_failures;
  return (
    <div className="space-y-8">
      <div className="grid grid-cols-1 gap-8 lg:grid-cols-2">
        <Panel title="Average time in each stage">
          <table className="w-full text-left">
            <thead className="border-b text-sm text-muted">
              <tr>
                <th className="px-5 py-2.5 font-medium">Stage</th>
                <th className="px-5 py-2.5 text-right font-medium">Cases</th>
                <th className="px-5 py-2.5 text-right font-medium">Average time</th>
              </tr>
            </thead>
            <tbody className="divide-y">
              {data.stage_times.map((s) => (
                <tr key={s.stage}>
                  <td className="px-5 py-2.5">{s.label}</td>
                  <td className="px-5 py-2.5 text-right">{s.cases}</td>
                  <td className="px-5 py-2.5 text-right font-bold">
                    {formatDuration(s.average_days)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </Panel>
        <div className="space-y-8">
          <Panel title="Cases by route">
            <ul className="divide-y">
              {data.by_route.map((r) => (
                <li key={r.route} className="flex justify-between px-5 py-2.5">
                  <span>{r.label}</span>
                  <span className="font-bold">{r.count}</span>
                </li>
              ))}
            </ul>
          </Panel>
          <Panel title="Needing attention">
            <dl className="divide-y">
              <div className="flex justify-between px-5 py-2.5">
                <dt>Overdue milestones</dt>
                <dd>
                  <Pill tone={data.overdue_milestone_count ? "fail" : "pass"}>{data.overdue_milestone_count}</Pill>
                </dd>
              </div>
              <div className="flex justify-between px-5 py-2.5">
                <dt>Review time breaches, open now</dt>
                <dd>
                  <Pill tone={data.sla_breaches.open ? "review" : "pass"}>
                    {data.sla_breaches.open} of {data.sla_breaches.total}
                  </Pill>
                </dd>
              </div>
              {failures && (
                <div className="flex justify-between px-5 py-2.5">
                  <dt>Notifications failing or given up</dt>
                  <dd>
                    <Pill tone={failures.failed + failures.dead ? "fail" : "pass"}>
                      {failures.failed} retrying, {failures.dead} gave up
                    </Pill>
                  </dd>
                </div>
              )}
            </dl>
          </Panel>
        </div>
      </div>
      {data.overdue_milestones.length > 0 && (
        <Panel title="Overdue milestones, oldest first">
          <ul className="divide-y">
            {data.overdue_milestones.map((m, i) => (
              <li key={i} className="flex flex-wrap items-baseline justify-between gap-2 px-5 py-3">
                <span>
                  <span className="font-bold">{m.label}</span>, {m.institution_name}
                  <span className="text-sm text-muted"> ({m.reference})</span>
                </span>
                <span className="text-sm text-fail">
                  {m.days_overdue} {m.days_overdue === 1 ? "day" : "days"} late, due {formatDate(m.due_at)}
                </span>
              </li>
            ))}
          </ul>
        </Panel>
      )}
    </div>
  );
}

// --- Admin audit log ---------------------------------------------------------------------

const LIMIT = 25;

const LEASE_TIER_LABEL: Record<string, string> = {
  breached: "Cliff passed",
  ok: "Covers the course",
  unreadable: "Check the expiry date",
  unknown: "Check the tenure",
  unknown_course: "Course length not set",
};

function leaseLabel(row: LeaseRisk): string {
  if (row.tier.startsWith("within_")) {
    return `${row.days_remaining} ${row.days_remaining === 1 ? "day" : "days"} to the cliff`;
  }
  return LEASE_TIER_LABEL[row.tier] ?? row.tier;
}

function LeaseRiskPanel({ filters }: { filters: ReportFilters }) {
  const lease = useQuery({
    queryKey: ["reports", "lease-risk", filters],
    queryFn: () => fetchLeaseRisk(filters),
  });
  if (!lease.data) return null;
  if (lease.data.length === 0) {
    return (
      <Panel title="Land lease risk" className="mb-8">
        <p className="px-5 py-4 text-muted">No case on leased land.</p>
      </Panel>
    );
  }
  return (
    <Panel title="Land lease risk, nearest the cliff first" className="mb-8">
      <p className="px-5 pt-3 text-sm text-muted">
        Provisional: the course lengths are a working table, not yet verified against the handbook.
      </p>
      <ul className="divide-y">
        {lease.data.map((row) => (
          <li key={row.application_id} className="flex flex-wrap items-baseline justify-between gap-2 px-5 py-3">
            <span>
              <Link to={`/applications/${row.application_id}`} className="font-bold underline">
                {row.reference}
              </Link>
              , {row.institution}
              <span className="text-sm text-muted">
                {" "}({row.programme ?? "no programme"}, last safe admission{" "}
                {row.last_safe_admission ? formatDate(row.last_safe_admission) : "unknown"})
              </span>
            </span>
            <Pill tone={row.tier === "breached" ? "fail" : row.tier === "ok" ? "pass" : "review"}>
              {leaseLabel(row)}
            </Pill>
          </li>
        ))}
      </ul>
    </Panel>
  );
}

/** Cases whose fee ledger no longer matches the audit trail. Amounts are illustrative. */
function FeeReconciliationPanel({ filters }: { filters: ReportFilters }) {
  const mismatches = useQuery({
    queryKey: ["reports", "fees", "mismatches", filters],
    queryFn: () => fetchFeeReport(filters, true),
  });
  if (!mismatches.data) return null;
  return (
    <Panel title="Fee ledger reconciliation" className="mb-8">
      <p className="px-5 pt-3 text-sm text-muted">
        {mismatches.data.disclaimer} A line that does not match its audit event is listed here.
      </p>
      {mismatches.data.cases.length === 0 ? (
        <p className="px-5 py-4 text-muted">Every fee line matches the audit trail.</p>
      ) : (
        <ul className="divide-y">
          {mismatches.data.cases.map((row) => (
            <li key={row.application_id} className="flex flex-wrap items-baseline justify-between gap-2 px-5 py-3">
              <span>
                <Link to={`/applications/${row.application_id}`} className="font-bold underline">
                  {row.reference}
                </Link>
                , {row.institution}
              </span>
              <Pill tone="fail">Does not match the audit trail</Pill>
            </li>
          ))}
        </ul>
      )}
    </Panel>
  );
}

function AuditLog() {
  const [actor, setActor] = useState("");
  const [eventType, setEventType] = useState("");
  const [applicationId, setApplicationId] = useState("");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [offset, setOffset] = useState(0);
  const [exportMessage, setExportMessage] = useState<string | null>(null);
  const staff = useQuery({ queryKey: ["staff"], queryFn: fetchStaff });
  const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
  const badId = applicationId !== "" && !uuid.test(applicationId.trim());
  const params = {
    actor_id: actor,
    event_type: eventType,
    application_id: badId ? "" : applicationId.trim(),
    date_from: from,
    date_to: to,
    limit: LIMIT,
    offset,
  };
  const { data, isLoading, error } = useQuery({ queryKey: ["audit-log", params], queryFn: () => fetchAuditLog(params) });
  const reset = <T,>(fn: (v: T) => void) => (v: T) => {
    setOffset(0);
    fn(v);
  };

  return (
    <Panel
      title="Audit log"
      className="mt-8"
      actions={
        <>
        <IntegrityCheck />
        <Button
          size="sm"
          onClick={() =>
            downloadReport("audit.csv", {
              event_type: eventType,
              application_id: badId ? "" : applicationId.trim(),
              date_from: from,
              date_to: to,
            })
              .then((n) => setExportMessage(`${n} rows downloaded and recorded.`))
              .catch((e: Error) => setExportMessage(e.message))
          }
        >
          <Download size={14} aria-hidden /> Export (CSV)
        </Button>
        </>
      }
    >
      <div className="grid gap-4 px-5 py-4 sm:grid-cols-2 lg:grid-cols-5">
        <Field label="Who">
          <select value={actor} onChange={(e) => reset(setActor)(e.target.value)} className={small}>
            <option value="">Anyone</option>
            {staff.data?.map((u: StaffUser) => (
              <option key={u.id} value={u.id}>
                {u.full_name}
              </option>
            ))}
          </select>
        </Field>
        <Field label="What happened">
          <select value={eventType} onChange={(e) => reset(setEventType)(e.target.value)} className={small}>
            <option value="">Any event</option>
            {data?.event_types.map((t) => (
              <option key={t} value={t}>
                {t.replace(/_/g, " ")}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Case id" hint={badId ? "That is not a case id." : undefined}>
          <input value={applicationId} onChange={(e) => reset(setApplicationId)(e.target.value)} className={small} />
        </Field>
        <Field label="From">
          <input type="date" value={from} onChange={(e) => reset(setFrom)(e.target.value)} className={small} />
        </Field>
        <Field label="To">
          <input type="date" value={to} onChange={(e) => reset(setTo)(e.target.value)} className={small} />
        </Field>
      </div>
      {exportMessage && <p className="border-t px-5 py-2 text-sm text-muted">{exportMessage}</p>}
      {isLoading && <p className="border-t px-5 py-4 text-muted">Loading…</p>}
      {error && (
        <div className="border-t px-5 py-4">
          <ErrorText>{error.message}</ErrorText>
        </div>
      )}
      {data && data.items.length === 0 && <p className="border-t px-5 py-4 text-sm text-muted">No events match.</p>}
      {data && data.items.length > 0 && (
        <>
          <ul className="divide-y border-t">
            {data.items.map((e) => (
              <li key={e.id} className="px-5 py-3">
                <p className="flex flex-wrap items-baseline justify-between gap-x-4">
                  <span className="font-bold">{e.event_type.replace(/_/g, " ")}</span>
                  <time className="text-[13px] text-muted" dateTime={e.at}>
                    {formatDateTime(e.at)}
                  </time>
                </p>
                <p className="text-sm text-muted">
                  {e.actor}
                  {e.reference ? `, ${e.reference}` : ""}
                  {e.to_status ? `, ${e.from_status ?? "start"} to ${e.to_status}` : ""}
                </p>
              </li>
            ))}
          </ul>
          <nav aria-label="Audit log pages" className="flex items-center justify-between gap-3 border-t px-5 py-3">
            <Button size="sm" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - LIMIT))}>
              Newer
            </Button>
            <span className="text-sm text-muted">
              {offset + 1} to {Math.min(offset + LIMIT, data.total)} of {data.total}
            </span>
            <Button size="sm" disabled={offset + LIMIT >= data.total} onClick={() => setOffset(offset + LIMIT)}>
              Older
            </Button>
          </nav>
        </>
      )}
    </Panel>
  );
}

function formatDuration(days: number): string {
  const hours = Math.round(days * 24);
  if (hours >= 24) return `${days.toFixed(1)} days`;
  return hours >= 1 ? `${hours} h` : "Under an hour";
}
