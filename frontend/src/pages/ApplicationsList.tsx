import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useSearchParams } from "react-router";
import {
  ROUTE_LABELS,
  fetchAnalytics,
  fetchQueues,
  knownRegion,
  type QueueGroup,
  type QueueItem,
} from "../applications";
import { useAuth } from "../auth";
import { CaseHolderControls } from "../components/CaseHolder";
import Layout from "../components/Layout";
import {
  DueChip,
  EmptyState,
  ErrorText,
  OwnerBadge,
  PageHeader,
  QueueTabs,
  StatusPill,
  buttonClass,
  caseRef,
  formatAge,
  ownerLabel,
} from "../components/ui";
import { NEXT_STEP } from "./Dashboard";

const EMPTY: Record<string, { title: string; body: string }> = {
  assigned_to_me: { title: "Nothing is assigned to you", body: "Claim a case from the Unassigned tab to start work on it." },
  unassigned: { title: "No unassigned cases", body: "Cases appear here when an institution submits or a case reaches your stage." },
  with_others: { title: "Nothing with others", body: "Cases other people hold, or that are at another stage, show up here." },
  with_institution: { title: "Nothing is waiting on an institution", body: "Cases appear here after you ask an institution for a clarification." },
  decided: { title: "No decided cases yet", body: "Approved and rejected cases are kept here for reference." },
  with_you: { title: "Nothing needs you right now", body: "Drafts and clarification requests that wait for you appear here." },
  with_aicte: { title: "Nothing is with AICTE", body: "Submitted applications appear here while AICTE works on them." },
};

export default function ApplicationsList() {
  const { user } = useAuth();
  const isInstitution = user?.role === "institution";
  const isCommittee = user?.role === "committee_officer";
  const [active, setActive] = useState<string | null>(null);
  const [params, setParams] = useSearchParams();
  const state = params.get("state") ?? undefined;
  const asked = params.get("region") ?? undefined;
  // The queue only takes filters from staff; the region list tells us which codes are real.
  const { data: analytics } = useQuery({
    queryKey: ["analytics"],
    queryFn: fetchAnalytics,
    enabled: !isInstitution,
  });
  const region = !isInstitution && knownRegion(asked, analytics) ? asked : undefined;
  const regionUnknown = !isInstitution && !!asked && !!analytics && !knownRegion(asked, analytics);
  const regionName = analytics?.by_region.find((r) => r.code === region)?.name ?? region;
  const { data, isLoading, error } = useQuery({
    queryKey: ["queues", state, region],
    queryFn: () => fetchQueues({ state, region }),
  });

  const groups = data?.groups ?? [];
  // Start on the first tab that has something in it, but keep the user's own choice afterwards.
  const current = groups.find((g) => g.key === active) ?? groups.find((g) => g.items.length > 0) ?? groups[0];

  return (
    <Layout>
      <PageHeader
        title={isInstitution ? "Applications" : isCommittee ? "My queue" : "Work queue"}
        description={
          isInstitution
            ? "Applications you've drafted or submitted to AICTE, and who has them now."
            : isCommittee
              ? "Cases at a committee stage. Claim one to work on it."
              : "Submitted applications by who holds them. Drafts aren't shown until submitted."
        }
        actions={
          isInstitution && (
            <Link to="/applications/new" className={buttonClass("primary")}>
              New application
            </Link>
          )
        }
      />

      {!isInstitution && (state || region) && (
        <p className="mb-4 text-sm text-muted">
          Filtered to {region ? `${regionName} region` : state}.{" "}
          <button type="button" className="text-link underline" onClick={() => setParams({})}>
            Show all
          </button>
        </p>
      )}
      {regionUnknown && (
        <p className="mb-4 text-sm text-muted">That region isn&apos;t recognised; showing all regions.</p>
      )}
      {error && <ErrorText>{error.message}</ErrorText>}
      {isLoading && <p className="text-muted">Loading the queue…</p>}

      {data && current && (
        <>
          <QueueTabs
            label="Queue"
            tabs={groups.map((g) => ({ key: g.key, label: g.label, count: g.items.length }))}
            active={current.key}
            onChange={setActive}
          />
          {current.items.length === 0 ? (
            <EmptyState
              title={EMPTY[current.key]?.title ?? "Nothing here"}
              body={EMPTY[current.key]?.body}
              action={
                isInstitution && current.key === "with_you" ? (
                  <Link to="/applications/new" className={buttonClass("primary")}>
                    New application
                  </Link>
                ) : undefined
              }
            />
          ) : isInstitution ? (
            <InstitutionTable group={current} />
          ) : (
            <StaffTable group={current} meId={user?.id} />
          )}
        </>
      )}
    </Layout>
  );
}

const th = "px-5 py-3 font-normal";

function StaffTable({ group, meId }: { group: QueueGroup; meId?: string }) {
  const showActions = group.key !== "decided";
  return (
    <>
      <StaffCards group={group} meId={meId} showActions={showActions} />
      <div className="hidden min-w-0 overflow-x-auto rounded-[var(--radius-panel)] border bg-sheet lg:block">
        <StaffTableBody group={group} meId={meId} showActions={showActions} />
      </div>
    </>
  );
}

/** Below the desktop breakpoint each case is a ruled card instead of a table row. */
function StaffCards({ group, meId, showActions }: { group: QueueGroup; meId?: string; showActions: boolean }) {
  return (
    <ul className="min-w-0 divide-y overflow-hidden rounded-[var(--radius-panel)] border bg-sheet lg:hidden">
      {group.items.map((a) => (
        <li key={a.id} className="space-y-3 px-4 py-4">
          <div className="flex flex-wrap items-start justify-between gap-x-3 gap-y-1">
            <Link to={`/applications/${a.id}`} className="min-w-0 font-bold hover:underline">
              {a.institution_name}
            </Link>
            <StatusPill status={a.status} />
          </div>
          <p className="text-sm">
            {a.application_type_label} {a.academic_year}
            <span className="mt-0.5 block break-all text-muted">{caseRef(a)}</span>
          </p>
          <dl className="grid grid-cols-2 gap-x-4 gap-y-2 text-sm">
            <div>
              <dt className="text-muted">Route</dt>
              <dd>{ROUTE_LABELS[a.workflow_route]}</dd>
            </div>
            <div>
              <dt className="text-muted">Held by</dt>
              <dd>
                <OwnerBadge owner={a.owner} meId={meId} />
              </dd>
            </div>
            <div>
              <dt className="text-muted">Waiting</dt>
              <dd>{formatAge(a.waiting_since)}</dd>
            </div>
            {showActions && (
              <div>
                <dt className="text-muted">Due</dt>
                <dd>
                  <DueChip due={a.due_at} />
                </dd>
              </div>
            )}
          </dl>
          {showActions && <CaseHolderControls app={a} />}
        </li>
      ))}
    </ul>
  );
}

function StaffTableBody({ group, meId, showActions }: { group: QueueGroup; meId?: string; showActions: boolean }) {
  return (
    <>
      <table className="w-full text-left">
        <thead className="border-b text-sm text-muted">
          <tr>
            <th className={th}>Institution</th>
            <th className={th}>Application</th>
            <th className={th}>Route</th>
            <th className={th}>Stage</th>
            <th className={th}>Held by</th>
            <th className={th}>Waiting</th>
            <th className={th}>Due</th>
            {showActions && <th className={th}>
              <span className="sr-only">Actions</span>
            </th>}
          </tr>
        </thead>
        <tbody className="divide-y">
          {group.items.map((a) => (
            <StaffRow key={a.id} a={a} meId={meId} showActions={showActions} />
          ))}
        </tbody>
      </table>
    </>
  );
}

function StaffRow({ a, meId, showActions }: { a: QueueItem; meId?: string; showActions: boolean }) {
  return (
    <tr className="align-top transition-colors hover:bg-paper/70">
      <td className="px-5 py-3.5 font-bold">
        <Link to={`/applications/${a.id}`} className="hover:underline">
          {a.institution_name}
        </Link>
      </td>
      <td className="min-w-48 px-5 py-3.5">
        {a.application_type_label} {a.academic_year}
        <span className="block text-sm whitespace-nowrap text-muted">{caseRef(a)}</span>
      </td>
      <td className="px-5 py-3.5 text-sm">{ROUTE_LABELS[a.workflow_route]}</td>
      <td className="px-5 py-3.5">
        <StatusPill status={a.status} />
      </td>
      <td className="px-5 py-3.5">
        <OwnerBadge owner={a.owner} meId={meId} />
      </td>
      <td className="px-5 py-3.5 text-sm text-muted whitespace-nowrap">{formatAge(a.waiting_since)}</td>
      <td className="px-5 py-3.5">{showActions ? <DueChip due={a.due_at} /> : null}</td>
      {showActions && (
        <td className="px-5 py-3.5">
          <CaseHolderControls app={a} />
        </td>
      )}
    </tr>
  );
}

function InstitutionTable({ group }: { group: QueueGroup }) {
  return (
    <>
      <ul className="min-w-0 divide-y overflow-hidden rounded-[var(--radius-panel)] border bg-sheet lg:hidden">
        {group.items.map((a) => (
          <li key={a.id} className="space-y-2 px-4 py-4">
            <div className="flex flex-wrap items-start justify-between gap-x-3 gap-y-1">
              <Link to={`/applications/${a.id}`} className="min-w-0 font-bold hover:underline">
                {a.application_type_label} {a.academic_year}
              </Link>
              <StatusPill status={a.status} />
            </div>
            <p className="text-sm break-all text-muted">{caseRef(a)}</p>
            <p className="text-sm">
              <span className="text-muted">With </span>
              {ownerLabel(a.owner.role).toLowerCase()}. {NEXT_STEP[a.status]}
            </p>
            {a.status === "clarification_requested" && <DueChip due={a.due_at} />}
          </li>
        ))}
      </ul>
      <div className="hidden min-w-0 overflow-x-auto rounded-[var(--radius-panel)] border bg-sheet lg:block">
      <table className="w-full text-left">
        <thead className="border-b text-sm text-muted">
          <tr>
            <th className={th}>Application</th>
            <th className={th}>Reference</th>
            <th className={th}>With</th>
            <th className={th}>Next step</th>
            <th className={th}>Due</th>
            <th className={th}>Status</th>
          </tr>
        </thead>
        <tbody className="divide-y">
          {group.items.map((a) => (
            <tr key={a.id} className="transition-colors hover:bg-paper/70">
              <td className="px-5 py-3.5">
                <Link to={`/applications/${a.id}`} className="font-bold hover:underline">
                  {a.application_type_label} {a.academic_year}
                </Link>
              </td>
              <td className="px-5 py-3.5 text-sm text-muted">{caseRef(a)}</td>
              <td className="px-5 py-3.5">
                <OwnerBadge owner={a.owner} showPerson={false} />
              </td>
              <td className="px-5 py-3.5 text-sm text-muted">{NEXT_STEP[a.status]}</td>
              <td className="px-5 py-3.5">
                {a.status === "clarification_requested" ? <DueChip due={a.due_at} /> : null}
              </td>
              <td className="px-5 py-3.5">
                <StatusPill status={a.status} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      </div>
    </>
  );
}
