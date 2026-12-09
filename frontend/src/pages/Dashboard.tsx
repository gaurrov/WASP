import { useQuery } from "@tanstack/react-query";
import { ChevronRight } from "lucide-react";
import { Link } from "react-router";
import {
  ROUTE_LABELS,
  fetchAlerts,
  fetchAnalytics,
  fetchApplications,
  fetchRules,
  type ApplicationStatus,
  type ApplicationSummary,
  type WorkflowRoute,
} from "../applications";
import { canReview } from "../api";
import { useAuth } from "../auth";
import AlertCard from "../components/AlertCard";
import Layout from "../components/Layout";
import {
  EmptyState,
  PageHeader,
  Panel,
  StatusPill,
  buttonClass,
  formatDate,
} from "../components/ui";

// A committee officer's numbers describe their own queue, not cases they handled earlier.
const COMMITTEE_STAGES_TILES: { label: string; statuses: ApplicationStatus[] }[] = [
  { label: "At the expert visit stage", statuses: ["evc_review"] },
  { label: "At the hearing stage", statuses: ["sac_shc_review"] },
];

const STAGES: { label: string; statuses: ApplicationStatus[] }[] = [
  { label: "Scrutiny review", statuses: ["needs_review", "submitted", "processing"] },
  { label: "EVC / SAC-SHC", statuses: ["evc_review", "sac_shc_review"] },
  { label: "Ready for decision", statuses: ["ready_for_decision"] },
  { label: "With institution", statuses: ["clarification_requested"] },
  { label: "Decided", statuses: ["approved", "rejected"] },
];

/** What the institution should do next, in plain words. */
export const NEXT_STEP: Record<ApplicationStatus, string> = {
  draft: "Upload documents and submit",
  submitted: "Being checked",
  processing: "Being checked",
  needs_review: "Under scrutiny review",
  evc_review: "With Expert Visit Committee (EVC)",
  sac_shc_review: "With Standing Appellate / Hearing Committee (SAC/SHC)",
  ready_for_decision: "Awaiting final decision",
  clarification_requested: "Respond to the clarification request",
  approved: "Approved; keep certificates current",
  rejected: "Rejected; see the reviewer's reason",
};

export default function Dashboard() {
  const { user } = useAuth();
  const isStaff = !!user && user.role !== "institution";
  const rulesVisible = canReview(user?.role);
  const { data: apps = [] } = useQuery({ queryKey: ["applications"], queryFn: fetchApplications });
  const { data: alerts = [] } = useQuery({
    queryKey: ["alerts", "open"],
    queryFn: () => fetchAlerts({ status: "open" }),
  });
  const { data: rules = [] } = useQuery({ queryKey: ["rules"], queryFn: fetchRules, enabled: rulesVisible });
  const { data: analytics } = useQuery({ queryKey: ["analytics"], queryFn: fetchAnalytics, enabled: isStaff });
  if (!user) return null;

  const tiles = user.role === "committee_officer" ? COMMITTEE_STAGES_TILES : STAGES;
  const draftRules = rules.filter((r) => !r.internal && r.status !== "approved").length;
  // Staff see the cases in their own queue that nobody else holds; institutions see everything.
  const mine = (a: ApplicationSummary) =>
    ["reviewer", "committee_officer"].includes(a.owner.role) &&
    (user.role === "admin" || a.owner.role === user.role) &&
    (!a.owner.user_id || a.owner.user_id === user.id);
  const actionable = isStaff
    ? apps.filter(mine).sort((a, b) => (a.submitted_at ?? "").localeCompare(b.submitted_at ?? ""))
    : apps;

  return (
    <Layout>
      <PageHeader
        title={isStaff ? "Overview" : `Welcome, ${user.full_name}`}
        description={
          isStaff
            ? "Cases waiting for a decision, and compliance obligations falling due."
            : "Your applications and anything that needs your attention."
        }
        actions={
          !isStaff && (
            <Link to="/applications/new" className={buttonClass("primary")}>
              New application
            </Link>
          )
        }
      />

      {isStaff && (
        <dl
          className={`mb-8 grid grid-cols-2 overflow-hidden rounded-[var(--radius-panel)] border bg-sheet ${
            tiles.length === 2 ? "sm:grid-cols-2" : "sm:grid-cols-5"
          }`}
        >
          {tiles.map((s, i) => (
            <div
              key={s.label}
              className={`px-5 py-4 ${i > 0 ? "border-t sm:border-t-0 sm:border-l" : ""}`}
            >
              <dt className="text-sm text-muted">{s.label}</dt>
              <dd className="mt-1 text-[1.75rem] leading-none font-bold">
                {apps.filter((a) => s.statuses.includes(a.status)).length}
              </dd>
            </div>
          ))}
        </dl>
      )}

      {isStaff && analytics && (
        <div className="mb-8 grid gap-8 lg:grid-cols-2">
          <Panel
            title="Pending applications by age"
            actions={
              <span className="text-xs text-muted">
                {analytics.pending_count} pending{user.role === "committee_officer" ? " in your queue" : " total"}
              </span>
            }
          >
            <div className="space-y-3 px-5 py-4">
              {analytics.ageing_buckets.map((b) => {
                const max = Math.max(1, ...analytics.ageing_buckets.map((x) => x.count));
                const pct = Math.round((b.count / max) * 100);
                return (
                  <div key={b.bucket} className="space-y-1">
                    <div className="flex justify-between text-xs font-medium">
                      <span>{b.bucket}</span>
                      <span>{b.count}</span>
                    </div>
                    <div className="h-2 w-full overflow-hidden rounded-full bg-paper">
                      <div className="h-full rounded-full bg-ink transition-all" style={{ width: `${pct}%` }} />
                    </div>
                  </div>
                );
              })}
              <div className="mt-3 flex flex-wrap gap-2 border-t pt-3 text-xs text-muted">
                {Object.entries(analytics.by_route).map(([route, cnt]) => (
                  <span key={route} className="rounded bg-paper px-2 py-1">
                    {ROUTE_LABELS[route as WorkflowRoute] ?? route}: <strong className="text-ink">{cnt}</strong>
                  </span>
                ))}
              </div>
            </div>
          </Panel>

          <Panel
            title="By state"
            actions={<span className="text-xs text-muted">{analytics.total_submitted} submitted</span>}
          >
            {analytics.by_region.length === 0 ? (
              <p className="px-5 py-5 text-sm text-muted">No submitted applications across regions yet.</p>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-sm">
                  <thead className="border-b text-xs text-muted">
                    <tr>
                      <th className="px-5 py-2.5 font-normal">State</th>
                      <th className="px-3 py-2.5 font-normal">Total</th>
                      <th className="px-3 py-2.5 font-normal">Pending</th>
                      <th className="px-3 py-2.5 font-normal">Approved</th>
                      <th className="px-5 py-2.5 font-normal">Rejected</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y">
                    {analytics.by_region.map((r) => (
                      <tr key={r.region}>
                        <td className="px-5 py-2.5 font-medium">{r.region}</td>
                        <td className="px-3 py-2.5">{r.total}</td>
                        <td className="px-3 py-2.5 text-review">{r.pending}</td>
                        <td className="px-3 py-2.5 text-pass">{r.approved}</td>
                        <td className="px-5 py-2.5 text-fail">{r.rejected}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Panel>
        </div>
      )}

      <div className="grid items-start gap-8 lg:grid-cols-[1.45fr_1fr]">
        <Panel
          title={isStaff ? "Needs your action" : "Your applications"}
          actions={
            <Link to="/applications" className="text-sm text-muted hover:text-ink">
              View all
            </Link>
          }
        >
          <CaseList
            apps={actionable}
            showNextStep={!isStaff}
            empty={isStaff ? "Nothing is waiting for review." : "You haven't started an application yet."}
          />
        </Panel>

        <div className="space-y-8">
          <Panel
            title="Open alerts"
            actions={
              <Link to="/alerts" className="text-sm text-muted hover:text-ink">
                View all
              </Link>
            }
          >
            {alerts.length === 0 ? (
              <p className="px-5 py-5 text-sm text-muted">
                No open alerts. Certificates and deadlines are checked every hour.
              </p>
            ) : (
              <div className="divide-y">
                {alerts.slice(0, 3).map((a) => (
                  <AlertCard key={a.id} alert={a} variant="row" />
                ))}
              </div>
            )}
          </Panel>

          {rulesVisible && draftRules > 0 && (
            <Panel title="Rules awaiting verification">
              <div className="px-5 py-4 text-sm">
                <p>
                  {draftRules} regulatory rule{draftRules === 1 ? " uses a norm" : "s use norms"} not yet
                  checked against the handbook, so {draftRules === 1 ? "its" : "their"} findings are
                  marked provisional.
                </p>
                <Link to="/rules" className={`${buttonClass("secondary", "sm")} mt-3`}>
                  Verify rules
                </Link>
              </div>
            </Panel>
          )}
        </div>
      </div>
    </Layout>
  );
}

function CaseList({
  apps,
  showNextStep,
  empty,
}: {
  apps: ApplicationSummary[];
  showNextStep: boolean;
  empty: string;
}) {
  if (apps.length === 0) {
    return (
      <div className="p-5">
        <EmptyState title={empty} />
      </div>
    );
  }
  return (
    <ul className="divide-y">
      {apps.slice(0, 8).map((a) => (
        <li key={a.id}>
          <Link
            to={`/applications/${a.id}`}
            className="flex items-center gap-4 px-5 py-3.5 transition-colors hover:bg-paper/70"
          >
            <div className="min-w-0 flex-1">
              <p className="truncate font-bold">{a.institution_name}</p>
              <p className="truncate text-sm text-muted">
                {a.application_type_label} {a.academic_year}
                <span className="mx-2 text-rule-strong" aria-hidden>
                  |
                </span>
                {showNextStep ? NEXT_STEP[a.status] : `Submitted ${formatDate(a.submitted_at)}`}
              </p>
            </div>
            <StatusPill status={a.status} />
            <ChevronRight size={16} className="shrink-0 text-faint" aria-hidden />
          </Link>
        </li>
      ))}
    </ul>
  );
}
