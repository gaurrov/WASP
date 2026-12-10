import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState, type FormEvent } from "react";
import {
  ROUTE_LABELS,
  overrideRoute,
  previewRoute,
  type ApplicationDetail,
  type ApplicationStatus,
  type RoutingInfo,
  type WorkflowRoute,
} from "../applications";
import { Button, ErrorText, Field, Panel, Pill, inputClass, statusLabel, textareaClass } from "./ui";

const AFTER_DECISION = new Set<ApplicationStatus>(["approved", "rejected", "appeal_filed", "closed"]);

/** The stages a case will pass through, in plain words, with its bookends. */
function StageList({ stages, current }: { stages: ApplicationStatus[]; current?: ApplicationStatus }) {
  const steps = ["Submitted", ...stages.map(statusLabel), "Decision"];
  const at = current ? stages.indexOf(current) : -1;
  // Before the first stage a case sits at "Submitted"; once decided (or under appeal), at "Decision".
  const here = !current ? -1 : at >= 0 ? at + 1 : AFTER_DECISION.has(current) ? steps.length - 1 : 0;
  return (
    <ol className="divide-y text-sm">
      {steps.map((label, i) => (
        <li key={label} className="flex items-center gap-3 py-1.5">
          <span
            className={`grid size-5 shrink-0 place-items-center rounded-full text-[11px] font-bold ${
              i === here ? "bg-ink text-white" : "bg-paper text-muted ring-1 ring-rule ring-inset"
            }`}
            aria-hidden
          >
            {i + 1}
          </span>
          <span className={i === here ? "font-bold" : undefined}>{label}</span>
          {i === here && <span className="text-muted">you are here</span>}
        </li>
      ))}
    </ol>
  );
}

/** A routing result is provisional until a person verifies the mapping against the handbook. */
function ProvisionalNote({ note }: { note: string | null }) {
  return (
    <details className="group text-[13px]">
      <summary className="flex cursor-pointer list-none items-center gap-2 py-1">
        <Pill tone="review">Provisional routing</Pill>
        <span className="text-muted underline-offset-2 group-open:hidden hover:underline">Why provisional?</span>
        <span className="hidden text-muted underline-offset-2 group-open:inline hover:underline">Hide</span>
      </summary>
      <p className="mt-1.5 text-muted">
        {note ?? "This mapping has not been checked against the Approval Process Handbook."}
      </p>
    </details>
  );
}

function useDebounced<T>(value: T, ms = 300): T {
  const [v, setV] = useState(value);
  useEffect(() => {
    const t = setTimeout(() => setV(value), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
  return v;
}

/** "Where this will go": the route the rules derive from what the applicant has typed so far. */
export function RoutePreviewPanel({
  type,
  academicYear,
  intake,
  accredited,
}: {
  type: string;
  academicYear: string;
  intake: string;
  accredited?: boolean;
}) {
  const key = useDebounced({ type, academicYear, intake, accredited });
  const { data, isLoading, error } = useQuery({
    queryKey: ["route-preview", key],
    enabled: !!key.type,
    placeholderData: (prev) => prev,
    queryFn: () =>
      previewRoute({
        application_type: key.type,
        academic_year: /^\d{4}-\d{2}$/.test(key.academicYear) ? key.academicYear : undefined,
        declared: {
          ...(key.intake === "" ? {} : { sanctioned_intake: Number(key.intake) }),
          ...(key.accredited === undefined ? {} : { accredited: key.accredited }),
        },
      }),
  });

  return (
    <Panel title="Where this will go">
      <div className="space-y-3 px-5 py-4" aria-live="polite">
        {isLoading && <p className="text-sm text-muted">Working out the route…</p>}
        {error && <ErrorText>{error.message}</ErrorText>}
        {data && (
          <>
            <div>
              <p className="font-bold">{ROUTE_LABELS[data.route]}</p>
              <p className="mt-0.5 text-sm text-muted">{data.reason}</p>
            </div>
            <StageList stages={data.stages} />
            <p className="text-[13px] text-muted">
              {data.rule_code ? `Rule ${data.rule_code}, version ${data.version}. ` : ""}
              The route follows from the type and the intake you declare. You don't choose it, and an
              administrator can change it during scrutiny.
            </p>
            {data.provisional && <ProvisionalNote note={data.norm_note} />}
          </>
        )}
      </div>
    </Panel>
  );
}

function Provenance({ routing }: { routing: RoutingInfo }) {
  return (
    <>
      <p className="text-sm text-muted">{routing.reason}</p>
      {routing.rule_code && (
        <p className="mt-1 text-[13px] text-muted">
          Rule {routing.rule_code}, version {routing.version}
        </p>
      )}
      {routing.overridden && (
        <p className="mt-2 rounded-[var(--radius-control)] border border-review/30 bg-review-soft px-3 py-2 text-[13px]">
          {routing.overridden_by
            ? `Changed by ${routing.overridden_by_name ?? "an administrator"}: ${routing.override_reason}`
            : "AICTE changed this route during scrutiny."}
        </p>
      )}
    </>
  );
}

/** The case file's route panel. Admins may change the route until the case leaves scrutiny. */
export function RouteSummary({ app, canChange }: { app: ApplicationDetail; canChange: boolean }) {
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const [route, setRoute] = useState<WorkflowRoute>(app.workflow_route);
  const [reason, setReason] = useState("");

  const change = useMutation({
    mutationFn: () => overrideRoute(app.id, { route, reason: reason.trim() }),
    onSuccess: () => {
      setOpen(false);
      setReason("");
      for (const k of ["application", "workflow", "findings", "journey", "next-action"]) {
        queryClient.invalidateQueries({ queryKey: [k, app.id] });
      }
      queryClient.invalidateQueries({ queryKey: ["applications"] });
    },
  });

  const inScrutiny = ["draft", "submitted", "processing", "needs_review", "clarification_requested"].includes(
    app.status,
  );
  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    change.mutate();
  };
  const reasonShort = reason.trim().length > 0 && reason.trim().length < 5;

  return (
    <Panel
      title="Approval route"
      actions={
        canChange && inScrutiny && !open ? (
          <Button size="sm" variant="ghost" onClick={() => setOpen(true)}>
            Change route
          </Button>
        ) : undefined
      }
    >
      <div className="space-y-2 px-5 py-4">
        <p className="font-bold">{ROUTE_LABELS[app.workflow_route]}</p>
        {app.routing ? (
          <>
            <Provenance routing={app.routing} />
            {app.routing.provisional && <ProvisionalNote note={app.routing.norm_note} />}
          </>
        ) : (
          <p className="text-sm text-muted">Route chosen by applicant (before automatic routing)</p>
        )}
        {open && (
          <form onSubmit={onSubmit} className="space-y-3 border-t pt-3">
            <Field label="New route">
              <select value={route} onChange={(e) => setRoute(e.target.value as WorkflowRoute)} className={inputClass}>
                {(Object.entries(ROUTE_LABELS) as [WorkflowRoute, string][]).map(([code, label]) => (
                  <option key={code} value={code}>
                    {label}
                  </option>
                ))}
              </select>
            </Field>
            <Field label="Reason" hint={reasonShort ? "Say a little more: at least 5 characters." : "Recorded in the audit trail."}>
              <textarea
                required
                minLength={5}
                value={reason}
                onChange={(e) => setReason(e.target.value)}
                className={textareaClass}
              />
            </Field>
            {change.error && <ErrorText>{change.error.message}</ErrorText>}
            <div className="flex gap-2">
              <Button
                type="submit"
                variant="primary"
                size="sm"
                disabled={change.isPending || route === app.workflow_route || reason.trim().length < 5}
              >
                {change.isPending ? "Saving…" : "Change route"}
              </Button>
              <Button type="button" size="sm" variant="ghost" onClick={() => setOpen(false)}>
                Cancel
              </Button>
            </div>
          </form>
        )}
        {!open && <StageList stages={routeStages(app.workflow_route)} current={app.status as ApplicationStatus} />}
      </div>
    </Panel>
  );
}

const LADDERS: Record<WorkflowRoute, ApplicationStatus[]> = {
  scrutiny_only: ["needs_review", "ready_for_decision"],
  scrutiny_evc: ["needs_review", "evc_review", "ready_for_decision"],
  evc_sac_shc: ["needs_review", "evc_review", "sac_shc_review", "ready_for_decision"],
};

const routeStages = (route: WorkflowRoute) => LADDERS[route];
