import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import { downloadReport, verifyAudit } from "../reports";
import {
  ROUTE_LABELS,
  decideAppeal,
  decideApplication,
  fetchFindings,
  fileAppeal,
  humanize,
  lowerFirst,
  openApprovalOrder,
  recommendApplication,
  requestClarification,
  scheduleAppealHearing,
  signApprovalOrder,
  transitionStage,
  type ApplicationDetail,
  type Owner,
  type Workflow,
  type WorkflowRoute,
  type WorkflowEvent,
} from "../applications";
import { useAuth } from "../auth";
import { RECOMMENDATION_LABELS, STAGE_TITLES, type Recommendation } from "../milestones";
import { holderBlock } from "./CaseHolder";
import { ConditionsEditor, blankCondition, conditionsValid, toPayload, type ConditionDraft } from "./ConditionsEditor";
import { RecommendationNote, useMilestones } from "./MilestonePanel";
import { Button, Notice, Panel, Pill, formatDate, formatDateTime, formatINR, inputClass, isStatus, ownerLabel, statusLabel, textareaClass } from "./ui";

const OPEN = ["fail", "needs_review", "unable_to_determine"];

export function useInvalidateCase(applicationId: string) {
  const queryClient = useQueryClient();
  return () => {
    for (const key of ["application", "findings", "workflow", "journey", "next-action"]) {
      queryClient.invalidateQueries({ queryKey: [key, applicationId] });
    }
    queryClient.invalidateQueries({ queryKey: ["applications"] });
    queryClient.invalidateQueries({ queryKey: ["pending-tasks"] });
  };
}

function useFindings(app: ApplicationDetail, workflow?: Workflow) {
  return useQuery({
    queryKey: ["findings", app.id, workflow?.round ?? 0, app.status],
    queryFn: () => fetchFindings(app.id),
    enabled: app.status !== "draft",
  }).data;
}

/** The clarification request or final decision, shown at the top of the case. */
export function CaseNotice({ app, workflow }: { app: ApplicationDetail; workflow?: Workflow }) {
  const { user } = useAuth();
  const isStaff = user?.role === "reviewer" || user?.role === "admin";
  const findings = useFindings(app, workflow);

  if (app.status === "clarification_requested" && workflow?.clarification) {
    const asked = findings?.filter((f) => workflow.clarification!.finding_ids.includes(f.id)) ?? [];
    return (
      <Notice
        tone="review"
        title={isStaff ? "Waiting for the institution to respond" : "AICTE has asked for a clarification"}
      >
        <p className="whitespace-pre-line">{workflow.clarification.message}</p>
        {asked.length > 0 && (
          <ul className="mt-2 list-disc space-y-0.5 pl-5">
            {asked.map((f) => (
              <li key={f.id}>{f.rule.title}</li>
            ))}
          </ul>
        )}
        {!isStaff && (
          <p className="mt-2">
            Replace or upload the documents below, then resubmit. Only the checks your changes affect will run
            again.
          </p>
        )}
      </Notice>
    );
  }

  if (workflow?.decision) {
    const approved = workflow.decision.decision === "approve";
    return (
      <Notice tone={approved ? "pass" : "fail"} title={`${approved ? "Approved" : "Rejected"}: the decision's reason`}>
        <p className="whitespace-pre-line">{workflow.decision.reason}</p>
        {approved && <ApprovalOrder app={app} esign={workflow.decision.esign} />}
      </Notice>
    );
  }
  return null;
}

function ApprovalOrder({ app, esign }: { app: ApplicationDetail; esign?: NonNullable<Workflow["decision"]>["esign"] }) {
  const { user } = useAuth();
  const invalidate = useInvalidateCase(app.id);
  const sign = useMutation({ mutationFn: () => signApprovalOrder(app.id), onSuccess: invalidate });
  const [openError, setOpenError] = useState<string | null>(null);
  return (
    <div className="mt-3 flex flex-wrap items-center gap-3 text-sm">
      <Button
        size="sm"
        onClick={() => {
          setOpenError(null);
          openApprovalOrder(app.id).catch((e: unknown) => setOpenError(e instanceof Error ? e.message : String(e)));
        }}
      >
        Approval order (PDF)
      </Button>
      {openError && <span className="text-fail">{openError}</span>}
      {esign ? (
        <span className="text-muted">Signed (mock): {esign.certificate.subject}</span>
      ) : (
        user?.role === "competent_authority" && (
          <Button size="sm" variant="stamp" disabled={sign.isPending} onClick={() => sign.mutate()}>
            eSign (mock)
          </Button>
        )
      )}
      {sign.error && <span className="text-fail">{sign.error.message}</span>}
    </div>
  );
}

/** The reviewer's and committee officer's controls. What happens next, in words, is the next-action
 * card (NextActionCard); this renders only the buttons that act on it. */
export function CaseActions({ app, workflow }: { app: ApplicationDetail; workflow?: Workflow }) {
  const { user } = useAuth();
  const isStaff = user?.role === "reviewer" || user?.role === "admin";
  const findings = useFindings(app, workflow);
  const openIds = findings?.filter((f) => OPEN.includes(f.status)).map((f) => f.id) ?? [];

  const decidable = app.status === "ready_for_decision" && workflow?.waiting_for === "reviewer";
  if (!workflow) return null;
  if ((user?.role === "competent_authority" || user?.role === "admin") && decidable) {
    return <AuthorityActions app={app} workflow={workflow} />;
  }
  if (user?.role === "competent_authority" && app.status === "appeal_filed") {
    return <AppealActions app={app} workflow={workflow} />;
  }
  if (user?.role === "institution" && app.status === "rejected" && appealOpen(workflow)) {
    return <InstitutionAppeal app={app} workflow={workflow} />;
  }
  if (isStaff && workflow?.waiting_for === "reviewer" && !decidable) {
    return <ReviewerActions app={app} workflow={workflow} openFindingIds={openIds} />;
  }
  // Committee officers move their own stage along; findings, clarification and decisions are not theirs.
  const committeeStage = app.status === "evc_review" || app.status === "sac_shc_review";
  if (user?.role === "committee_officer" && workflow?.waiting_for === "reviewer" && committeeStage) {
    return <ReviewerActions app={app} workflow={workflow} openFindingIds={openIds} committeeOnly />;
  }

  return null;
}

/** Findings that were flagged at scrutiny. Reviewed ones are not "open" any more, so say so. */
export function findingsSummary(flagged: number, workflow: Workflow): string {
  if (flagged === 0) return "Every check passed.";
  const noun = `finding${flagged === 1 ? "" : "s"}`;
  if (workflow.unreviewed_findings > 0) {
    return `${flagged} flagged ${noun}, ${workflow.unreviewed_findings} not yet reviewed.`;
  }
  const confirmed = workflow.confirmed_deficiencies;
  return `${flagged} ${noun} flagged at scrutiny, all reviewed${
    confirmed ? `; ${confirmed} confirmed as a deficiency` : ""
  }.`;
}

function ReviewerActions({
  app,
  workflow,
  openFindingIds,
  committeeOnly = false,
}: {
  app: ApplicationDetail;
  workflow: Workflow;
  openFindingIds: string[];
  committeeOnly?: boolean;
}) {
  const { user } = useAuth();
  const invalidate = useInvalidateCase(app.id);
  const { data: milestones } = useMilestones(app);
  const [mode, setMode] = useState<"advance" | "revert" | "clarify" | "approve" | "reject" | null>(null);
  const [text, setText] = useState("");
  const [error, setError] = useState<string | null>(null);

  const act = useMutation({
    mutationFn: () => {
      if (mode === "advance") return transitionStage(app.id, "advance", text);
      if (mode === "revert") return transitionStage(app.id, "revert", text);
      if (mode === "clarify") return requestClarification(app.id, text, openFindingIds);
      return recommendApplication(app.id, mode === "approve" ? "approve" : "reject", text);
    },
    onSuccess: () => {
      setMode(null);
      setText("");
      setTimeout(invalidate, 800);
    },
    onError: (e) => setError(e.message),
  });

  const scrutinyBlocked =
    workflow.unreviewed_findings > 0
      ? `Review every open finding first. ${workflow.unreviewed_findings} left.`
      : workflow.confirmed_deficiencies > 0
        ? `${workflow.confirmed_deficiencies} confirmed deficiency. Ask for a clarification or reject.`
        : null;

  const multiStagePending =
    app.workflow_route !== "scrutiny_only" && app.status !== "ready_for_decision"
      ? `Complete ${statusLabel(app.status)} stage first.`
      : null;

  const committeeStage = app.status === "evc_review" || app.status === "sac_shc_review";
  const milestonesBlocked =
    committeeStage && workflow.missing_milestones.length > 0
      ? `Record these first: ${workflow.missing_milestones.join(", ")}.`
      : null;
  const heldBy = holderBlock(app, user);
  const approveBlocked = heldBy ?? scrutinyBlocked ?? multiStagePending;
  const advanceBlocked = heldBy ?? (app.status === "needs_review" ? scrutinyBlocked : milestonesBlocked);

  const choose = (m: typeof mode) => {
    setMode(mode === m ? null : m);
    setError(null);
  };

  const confirmLabel: Record<NonNullable<typeof mode>, string> = {
    advance: workflow.next_stage ? `Advance to ${statusLabel(workflow.next_stage)}` : "Advance stage",
    revert: workflow.previous_stage ? `Revert to ${statusLabel(workflow.previous_stage)}` : "Revert stage",
    clarify: "Send request",
    approve: "Recommend approval",
    reject: "Recommend rejection",
  };

  return (
    <Panel
      title={committeeOnly ? "Committee stage" : "Committee & decision"}
      actions={<Pill tone="info">{ROUTE_LABELS[app.workflow_route] ?? app.workflow_route}</Pill>}
    >
      <div className="space-y-4 px-5 py-4">
        {heldBy && <p className="rounded-[var(--radius-control)] bg-review-soft px-3 py-2 text-sm text-review">{heldBy}</p>}
        {app.status === "ready_for_decision" && <RecommendationNote milestones={milestones} />}
        <p className="text-sm text-muted">{findingsSummary(openFindingIds.length, workflow)}</p>

        <div className="grid gap-2">
          {workflow.next_stage && app.workflow_route !== "scrutiny_only" && (
            <>
              <Button
                variant="primary"
                onClick={() => choose("advance")}
                disabled={advanceBlocked !== null}
                aria-pressed={mode === "advance"}
              >
                Advance to {statusLabel(workflow.next_stage)}…
              </Button>
              {advanceBlocked && <p className="text-[13px] text-muted">{advanceBlocked}</p>}
            </>
          )}
          {!committeeOnly && app.status === "needs_review" && (
            <>
              {app.workflow_route === "scrutiny_only" && (
                <Button
                  onClick={() => choose("approve")}
                  disabled={approveBlocked !== null}
                  aria-pressed={mode === "approve"}
                >
                  Recommend approval…
                </Button>
              )}
              {approveBlocked && app.workflow_route === "scrutiny_only" && (
                <p className="text-[13px] text-muted">{approveBlocked}</p>
              )}
            </>
          )}
          {workflow.previous_stage && (
            <Button onClick={() => choose("revert")} disabled={heldBy !== null} aria-pressed={mode === "revert"}>
              Revert to {statusLabel(workflow.previous_stage)}…
            </Button>
          )}
          {!committeeOnly && (
            <Button onClick={() => choose("clarify")} disabled={openFindingIds.length === 0 || heldBy !== null} aria-pressed={mode === "clarify"}>
              Request clarification…
            </Button>
          )}
          {!committeeOnly && app.status === "needs_review" && (
            <Button onClick={() => choose("reject")} disabled={heldBy !== null} aria-pressed={mode === "reject"}>
              Recommend rejection…
            </Button>
          )}
        </div>

        {mode && (
          <form
            onSubmit={(e) => {
              e.preventDefault();
              act.mutate();
            }}
            className="space-y-2 border-t pt-4"
          >
            <label className="block">
              <span className="text-sm font-bold">
                {mode === "clarify"
                  ? "What should the institution fix?"
                  : mode === "advance"
                    ? "Stage completion summary / remarks"
                    : mode === "revert"
                      ? "Mandatory reason for reverting stage"
                      : `Reason for the recommended ${mode === "approve" ? "approval" : "rejection"}`}
              </span>
              <textarea
                required
                minLength={5}
                value={text}
                onChange={(e) => setText(e.target.value)}
                rows={4}
                placeholder={
                  mode === "clarify"
                    ? "All open findings are attached to the request."
                    : mode === "revert"
                      ? "State clearly why this application is being reverted to the previous stage."
                      : "Recorded in the audit trail and shown to the institution."
                }
                className={textareaClass}
              />
            </label>
            {error && <p className="text-sm text-fail">{error}</p>}
            <Button type="submit" variant="primary" disabled={act.isPending} className="w-full">
              {confirmLabel[mode]}
            </Button>
          </form>
        )}
      </div>
    </Panel>
  );
}

/** A rejection can still be appealed until the window in the decision closes. */
function appealOpen(workflow: Workflow): boolean {
  const until = workflow.decision?.appeal_until;
  return Boolean(until) && new Date(until as string) >= new Date();
}

/** The competent authority decides a case the reviewer recommended on. Admins may only revert. */
function AuthorityActions({ app, workflow }: { app: ApplicationDetail; workflow: Workflow }) {
  const { user } = useAuth();
  const invalidate = useInvalidateCase(app.id);
  const [mode, setMode] = useState<"approve" | "conditions" | "reject" | "revert" | null>(null);
  const [text, setText] = useState("");
  const [conditions, setConditions] = useState<ConditionDraft[]>([]);
  const [error, setError] = useState<string | null>(null);
  const advice = workflow.recommendation;
  const canDecide = user?.role === "competent_authority";
  // Following the advice needs no reason; departing from it, or reverting, does.
  const decisionMode = mode === "conditions" ? "approve" : mode;
  // A rejection always needs grounds the institution can act on; so does departing from advice.
  const needsReason = mode === "revert" || mode === "reject" || advice?.recommendation !== decisionMode;
  const heldBy = holderBlock(app, user);
  const committeeWithConditions = advice?.value === "supports_with_conditions";

  const act = useMutation({
    mutationFn: () =>
      mode === "revert"
        ? transitionStage(app.id, "revert", text)
        : decideApplication(
            app.id,
            mode === "reject" ? "reject" : "approve",
            text,
            mode === "conditions" ? conditions.map(toPayload) : undefined,
          ),
    onSuccess: () => {
      setMode(null);
      setText("");
      setConditions([]);
      setTimeout(invalidate, 800);
    },
    onError: (e) => setError(e.message),
  });

  const choose = (m: typeof mode) => {
    setMode(mode === m ? null : m);
    setError(null);
    // The committee's rationale is a starting point only; the authority edits it before saving.
    if (m === "conditions" && conditions.length === 0)
      setConditions([blankCondition(committeeWithConditions ? (advice?.reason ?? "") : "")]);
  };

  return (
    <Panel title="Decision" actions={<Pill tone="info">{ROUTE_LABELS[app.workflow_route] ?? app.workflow_route}</Pill>}>
      <div className="space-y-4 px-5 py-4">
        {heldBy && <p className="rounded-[var(--radius-control)] bg-review-soft px-3 py-2 text-sm text-review">{heldBy}</p>}
        <p className="text-sm text-muted">
          {advice
            ? `Recommended to ${advice.recommendation === "approve" ? "approve" : "reject"} by ${
                advice.source === "committee" ? "the committee" : "the reviewer"
              }: ${advice.reason}`
            : "No recommendation was recorded."}
        </p>
        <div className="grid gap-2">
          {canDecide && (
            <>
              <Button variant="approve" onClick={() => choose("approve")} disabled={heldBy !== null} aria-pressed={mode === "approve"}>
                Approve…
              </Button>
              <Button variant="stamp" onClick={() => choose("conditions")} disabled={heldBy !== null} aria-pressed={mode === "conditions"}>
                Approve with conditions…
              </Button>
              <Button variant="danger" onClick={() => choose("reject")} disabled={heldBy !== null} aria-pressed={mode === "reject"}>
                Reject…
              </Button>
            </>
          )}
          {workflow.previous_stage && (
            <Button onClick={() => choose("revert")} disabled={heldBy !== null} aria-pressed={mode === "revert"}>
              Revert to {statusLabel(workflow.previous_stage)}…
            </Button>
          )}
        </div>
        {mode && (
          <form
            onSubmit={(e) => {
              e.preventDefault();
              act.mutate();
            }}
            className="space-y-2 border-t pt-4"
          >
            {mode === "conditions" && (
              <>
                {committeeWithConditions && (
                  <Notice tone="info" title="The committee supports this with conditions">
                    Its reason is filled in as the first condition. This text will be visible to the institution once you approve. Edit it before saving.
                  </Notice>
                )}
                <ConditionsEditor value={conditions} onChange={setConditions} />
              </>
            )}
            <label className="block">
              <span className="text-sm font-bold">
                {mode === "revert"
                  ? "Mandatory reason for reverting"
                  : mode === "reject"
                    ? "Reason for rejecting (the institution reads this and can appeal against it)"
                    : needsReason
                    ? "Reason (you differ from the recommendation)"
                    : "Reason (optional when you agree; the institution then sees a standard sentence)"}
              </span>
              <textarea
                required={needsReason}
                minLength={needsReason ? 5 : undefined}
                value={text}
                onChange={(e) => setText(e.target.value)}
                rows={4}
                className={textareaClass}
              />
            </label>
            {error && <p className="text-sm text-fail">{error}</p>}
            <Button
              type="submit"
              variant={mode === "approve" ? "approve" : mode === "conditions" ? "stamp" : mode === "reject" ? "danger" : "primary"}
              disabled={act.isPending || (mode === "conditions" && !conditionsValid(conditions))}
              className="w-full"
            >
              {mode === "revert"
                ? "Revert the case"
                : mode === "approve"
                  ? "Approve application"
                  : mode === "conditions"
                    ? "Approve with conditions"
                    : "Reject application"}
            </Button>
          </form>
        )}
      </div>
    </Panel>
  );
}

/** The competent authority schedules the hearing, then upholds or overturns the rejection. */
function AppealActions({ app, workflow }: { app: ApplicationDetail; workflow: Workflow }) {
  const { user } = useAuth();
  const invalidate = useInvalidateCase(app.id);
  const [hearing, setHearing] = useState("");
  const [outcome, setOutcome] = useState<"uphold" | "overturn" | null>(null);
  const [reason, setReason] = useState("");
  const [error, setError] = useState<string | null>(null);
  const appeal = workflow.appeal;
  const onDone = () => setTimeout(invalidate, 800);

  const schedule = useMutation({
    mutationFn: () => scheduleAppealHearing(app.id, hearing),
    onSuccess: onDone,
    onError: (e) => setError(e.message),
  });
  const decide = useMutation({
    mutationFn: () => decideAppeal(app.id, outcome ?? "uphold", reason),
    onSuccess: onDone,
    onError: (e) => setError(e.message),
  });

  return (
    <Panel title="Appeal">
      <div className="space-y-4 px-5 py-4">
        {appeal && <p className="whitespace-pre-line text-sm">{appeal.grounds}</p>}
        {!appeal?.hearing_on ? (
          <form
            onSubmit={(e) => {
              e.preventDefault();
              schedule.mutate();
            }}
            className="space-y-2"
          >
            <label className="block">
              <span className="text-sm font-bold">Hearing date</span>
              <input
                type="date"
                required
                value={hearing}
                onChange={(e) => setHearing(e.target.value)}
                disabled={user?.role !== "competent_authority"}
                className={inputClass}
              />
            </label>
            {error && <p className="text-sm text-fail">{error}</p>}
            <Button type="submit" disabled={!hearing || schedule.isPending || user?.role !== "competent_authority"}>
              Schedule hearing
            </Button>
          </form>
        ) : (
          <div className="space-y-3">
            <p className="text-sm text-muted">Hearing on {dateText(appeal.hearing_on)}.</p>
            {user?.role === "competent_authority" && (
              <div className="grid gap-2">
                <Button variant="approve" onClick={() => setOutcome("overturn")} aria-pressed={outcome === "overturn"}>
                  Overturn…
                </Button>
                <Button variant="danger" onClick={() => setOutcome("uphold")} aria-pressed={outcome === "uphold"}>
                  Uphold the rejection…
                </Button>
              </div>
            )}
            {outcome && (
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  decide.mutate();
                }}
                className="space-y-2 border-t pt-4"
              >
                <label className="block">
                  <span className="text-sm font-bold">Reasons for the appeal decision</span>
                  <textarea required minLength={5} value={reason} onChange={(e) => setReason(e.target.value)} rows={4} className={textareaClass} />
                </label>
                {error && <p className="text-sm text-fail">{error}</p>}
                <Button type="submit" variant="primary" disabled={decide.isPending} className="w-full">
                  {outcome === "overturn" ? "Overturn the rejection" : "Uphold the rejection"}
                </Button>
              </form>
            )}
          </div>
        )}
      </div>
    </Panel>
  );
}

/** The institution may appeal a rejection until the window closes, with its grounds. */
function InstitutionAppeal({ app, workflow }: { app: ApplicationDetail; workflow: Workflow }) {
  const invalidate = useInvalidateCase(app.id);
  const [grounds, setGrounds] = useState("");
  const [error, setError] = useState<string | null>(null);
  const act = useMutation({
    mutationFn: () => fileAppeal(app.id, grounds),
    onSuccess: () => {
      setGrounds("");
      setTimeout(invalidate, 800);
    },
    onError: (e) => setError(e.message),
  });
  return (
    <Panel title="Appeal this decision">
      <form
        onSubmit={(e) => {
          e.preventDefault();
          act.mutate();
        }}
        className="space-y-3 px-5 py-4"
      >
        <p className="text-sm text-muted">
          You can appeal until {dateText(workflow.decision?.appeal_until?.slice(0, 10))}. Say why the
          decision should change.
        </p>
        <textarea
          required
          minLength={20}
          value={grounds}
          onChange={(e) => setGrounds(e.target.value)}
          rows={5}
          className={textareaClass}
          aria-label="Grounds for appeal"
        />
        {error && <p className="text-sm text-fail">{error}</p>}
        <Button type="submit" disabled={act.isPending} className="w-full">
          Send appeal
        </Button>
      </form>
    </Panel>
  );
}

/** A status as shown in the audit trail: the label the status pill uses, not "Evc review". */
const stageText = (status: string | null) =>
  isStatus(status) ? statusLabel(status) : humanize(String(status));

const dateText = (iso?: string) => (iso ? formatDate(`${iso}T00:00:00`) : "an earlier date");

function milestoneSummary(e: WorkflowEvent): string {
  const label = String(e.payload.label ?? humanize(String(e.payload.kind))).toLowerCase();
  const rec = e.payload.recorded as { value?: Recommendation; date?: string; filename?: string } | undefined;
  if (rec?.value) return `a recommendation (advisory): ${RECOMMENDATION_LABELS[rec.value].toLowerCase()}`;
  if (rec?.filename) return `the visit report (${rec.filename})`;
  if (rec?.date) return `${label} for ${dateText(rec.date)}`;
  return label;
}

const ADAPTER_NAMES: Record<string, string> = {
  nsws: "NSWS",
  digilocker: "DigiLocker",
  esign: "eSign",
  sandes: "Sandes",
  payments: "Payments",
};

const EVENT_LABELS: Record<string, (e: WorkflowEvent) => string> = {
  application_created: () => "Draft created",
  application_submitted: () => "Submitted for review",
  application_resubmitted: () => "Resubmitted after clarification",
  application_evaluated: (e) => {
    const to = lowerFirst(stageText(e.to_status));
    if (e.payload.round === undefined) return `Compliance checks run; ${to}`; // pre-workflow events
    const rechecked = (e.payload.rechecked as string[]) ?? [];
    const carried = Number(e.payload.carried_over ?? 0);
    return `Round ${e.payload.round} checks: ${rechecked.length} rule${rechecked.length === 1 ? "" : "s"} run${
      carried ? `, ${carried} carried over` : ""
    }; ${to}`;
  },
  evaluation_requested: () => "Checks re-run on request",
  finding_reviewed: (e) =>
    `${e.payload.outcome === "override" ? "Overrode" : "Confirmed"} a finding${e.payload.comment ? `: “${e.payload.comment}”` : ""}`,
  clarification_requested: (e) => `Asked for a clarification: “${e.payload.message}”`,
  stage_advanced: (e) =>
    `Advanced to ${stageText(e.to_status)}${e.payload.reason ? `: “${e.payload.reason}”` : ""}`,
  stage_reverted: (e) => `Reverted to ${stageText(e.to_status)}: “${e.payload.reason}”`,
  stage_advance_blocked: (e) =>
    `Advance refused until these are recorded: ${((e.payload.missing as string[]) ?? []).join(", ")}`,
  milestones_opened: (e) =>
    `${STAGE_TITLES[String(e.payload.stage)] ?? "Committee stage"} milestones opened${Number(e.payload.round) > 1 ? ` (round ${e.payload.round})` : ""}`,
  milestone_voided: (e) => `Milestone voided: ${humanize(String(e.payload.kind)).toLowerCase()}`,
  milestone_completed: (e) => `Recorded ${milestoneSummary(e)}`,
  milestone_rescheduled: (e) =>
    `Rescheduled ${String(e.payload.label ?? "").toLowerCase()} from ${dateText((e.payload.previous as { date?: string })?.date)} to ${dateText((e.payload.recorded as { date?: string })?.date)}`,
  milestone_report_replaced: () => "Replaced the visit report",
  recommendation_made: (e) =>
    `Recommended ${e.payload.recommendation === "approve" ? "approval" : "rejection"}: “${e.payload.reason}”`,
  appeal_hearing_scheduled: (e) => `Appeal hearing set for ${dateText(String(e.payload.hearing_on))}`,
  appeal_decided: (e) =>
    `Appeal ${e.payload.outcome === "overturn" ? "allowed; the case is approved" : "dismissed; the case is closed"}: “${e.payload.reason}”`,
  evc_panel_confirmed: (e) => {
    const n = ((e.payload.expert_ids as string[]) ?? []).length;
    return `Expert panel of ${n} confirmed; visit on ${dateText(String(e.payload.visit_date))}`;
  },
  evc_panel_member_dropped: (e) => `A panel member was marked unavailable: “${e.payload.reason}”`,
  undertaking_created: (e) => `Condition of approval set: “${e.payload.text}”`,
  undertaking_evidence_submitted: () => "Evidence submitted for a condition of approval",
  undertaking_reviewed: (e) =>
    `Condition evidence ${e.payload.outcome === "accept" ? "accepted" : e.payload.outcome === "waive" ? "waived" : "sent back"}${e.payload.note ? `: “${e.payload.note}”` : ""}`,
  fee_entry_recorded: (e) =>
    `Fee ledger: ${humanize(String(e.payload.kind)).toLowerCase()} of ${formatINR(Number(e.payload.amount_paise))}`,
  evidence_pack_exported: () => "Evidence pack downloaded",
  integration_call: (e) =>
    `${ADAPTER_NAMES[String(e.payload.adapter)] ?? humanize(String(e.payload.adapter))} (${e.payload.mode}) ${String(e.payload.op).replace(/_/g, " ")}: ${e.payload.outcome}`,
  alert_raised: (e) => `Alert raised: ${e.payload.title}`,
  alert_overdue: (e) => `Alert overdue: ${e.payload.title}`,
  alert_escalated: (e) => `Alert escalated: ${e.payload.title}`,
  alert_reopened: (e) => `Alert reopened: ${e.payload.title}`,
  alert_acknowledged: (e) => `Alert acknowledged: ${e.payload.title}`,
  alert_resolved: (e) =>
    e.payload.automatic === false
      ? `Alert resolved by a reviewer: “${e.payload.note}”`
      : `Alert resolved automatically: ${e.payload.title}`,
  route_assigned: (e) =>
    e.payload.rule_code
      ? `Route set to ${ROUTE_LABELS[e.payload.route as WorkflowRoute] ?? String(e.payload.route)} by rule ${e.payload.rule_code} (provisional)`
      : `Route set to ${ROUTE_LABELS[e.payload.route as WorkflowRoute] ?? String(e.payload.route)}: ${e.payload.reason}`,
  route_overridden: (e) =>
    `Route changed from ${ROUTE_LABELS[e.payload.previous_route as WorkflowRoute] ?? String(e.payload.previous_route)} to ${ROUTE_LABELS[e.payload.route as WorkflowRoute] ?? String(e.payload.route)}${e.payload.reason ? `: “${e.payload.reason}”` : ""}`,
  notification_created: (e) => {
    const n = (e.payload.recipient_ids as string[] | undefined)?.length ?? Number(e.payload.recipient_count ?? 0);
    return `Told ${n} ${n === 1 ? "person" : "people"}: ${e.payload.title}`;
  },
  notification_skipped: (e) => `No one to tell: ${e.payload.title}`,
  notification_delivery_dead: (e) => `An email could not be delivered after ${e.payload.attempts} attempts`,
  notification_delivery_retried: () => "An email delivery was retried by an administrator",
  case_claimed: (e) => `Claimed by ${e.payload.assignee}`,
  case_assigned: (e) =>
    `Assigned to ${e.payload.assignee}${e.payload.note ? `: “${e.payload.note}”` : ""}`,
  case_unassigned: (e) => `Released by ${e.payload.previous_assignee ?? "the previous holder"}`,
  assignment_cleared: (e) =>
    `${e.payload.previous_assignee ?? "The holder"} no longer holds the case, which is now with the ${ownerLabel(e.payload.new_owner as Owner["role"]).toLowerCase()}`,
  application_decided: (e) => `${e.payload.decision === "approve" ? "Approved" : "Rejected"}: “${e.payload.reason}”`,
};

const DOCUMENT_EVENTS: Record<string, string> = {
  document_uploaded: "uploaded",
  compliance_document_updated: "renewed",
  document_processed: "read",
  document_reprocess_requested: "queued to be read again",
  document_deleted: "deleted",
};

/** Delivery chatter stays in the audit log but out of the case timeline. */
const QUIET_EVENTS = new Set(["notification_delivered", "notification_delivery_failed"]);

const MILESTONES = new Set(["application_submitted", "application_resubmitted", "clarification_requested", "application_decided"]);

/** Audit trail. Runs of document events collapse into one entry so decisions stay readable. */
/** Re-hash the audit chain (and, for one case, its documents) on the server. */
export function IntegrityCheck({ applicationId }: { applicationId?: string }) {
  const check = useMutation({ mutationFn: () => verifyAudit(applicationId) });
  const r = check.data;
  const mismatched = r?.documents?.mismatched ?? [];
  return (
    <div className="flex flex-wrap items-center gap-2">
      <Button size="sm" onClick={() => check.mutate()} disabled={check.isPending}>
        Verify integrity
      </Button>
      <span role="status">
        {r && r.intact && (
          <Pill tone="pass">
            Intact: {r.events ?? r.checked} events
            {r.documents && `, ${r.documents.checked} documents match`}
          </Pill>
        )}
      </span>
      {r && !r.intact && (
        <Pill tone="fail">{r.broken ? `Broken at event ${r.broken.seq}` : "Document changed"}</Pill>
      )}
      {r && !r.intact && (
        <div className="w-full">
          <Notice tone="fail" title="The audit trail does not match its record">
            {r.broken && (
              <p className="font-mono text-xs break-all">
                Event {r.broken.event_id ?? "(global chain)"}: expected{" "}
                {r.broken.expected.slice(0, 12)}, stored {r.broken.stored.slice(0, 12)}
              </p>
            )}
            {mismatched.map((d) => (
              <p key={d.id} className="text-sm">Document changed since upload: {d.filename}</p>
            ))}
          </Notice>
        </div>
      )}
      {check.isError && <p className="text-sm text-fail">Could not check the trail.</p>}
    </div>
  );
}

/** Zip of the case record, audit chain, findings and documents. Staff only. */
export function EvidencePackButton({ applicationId }: { applicationId: string }) {
  const pack = useMutation({
    mutationFn: () => downloadReport(`applications/${applicationId}/evidence-pack.zip`, { files: "false" }),
  });
  return (
    <>
      <Button size="sm" onClick={() => pack.mutate()} disabled={pack.isPending}>
        Evidence pack
      </Button>
      {pack.isError && <p className="text-sm text-fail">Could not build the evidence pack.</p>}
    </>
  );
}

export function Timeline({ workflow, actions }: { workflow: Workflow; actions?: ReactNode }) {
  type Row = { label: string; actor: string | null; at: string; milestone: boolean };
  const rows: Row[] = [];
  let run: { counts: Record<string, number>; actor: string | null; at: string } | null = null;

  const flush = () => {
    if (!run) return;
    const parts = Object.entries(run.counts).map(([verb, n]) => `${n} ${verb}`);
    rows.push({ label: `Documents: ${parts.join(", ")}`, actor: run.actor, at: run.at, milestone: false });
    run = null;
  };

  for (const e of workflow.events) {
    if (QUIET_EVENTS.has(e.event_type)) continue;
    const verb = DOCUMENT_EVENTS[e.event_type];
    if (verb) {
      run ??= { counts: {}, actor: e.actor, at: e.created_at };
      run.counts[verb] = (run.counts[verb] ?? 0) + 1;
      run.actor ??= e.actor;
      continue;
    }
    flush();
    const label = EVENT_LABELS[e.event_type]?.(e) ?? humanize(e.event_type);
    rows.push({ label, actor: e.actor, at: e.created_at, milestone: MILESTONES.has(e.event_type) });
  }
  flush();

  return (
    <Panel title="Audit trail" actions={actions}>
      <ol className="px-5 py-4">
        {rows.map((r, i) => (
          <li key={i} className="relative flex gap-4 pb-4 last:pb-0">
            {i < rows.length - 1 && <span className="absolute top-3 bottom-0 left-[5px] w-px bg-rule" aria-hidden />}
            <span
              className={`relative mt-1.5 size-[11px] shrink-0 rounded-full border-2 ${
                r.milestone ? "border-stamp bg-stamp" : "border-rule-strong bg-sheet"
              }`}
              aria-hidden
            />
            <div className="min-w-0 flex-1 sm:flex sm:gap-4">
              <p className={`flex-1 text-[15px] ${r.milestone ? "font-bold" : ""}`}>
                {r.label}
                {r.actor && <span className="font-normal text-muted">, {r.actor}</span>}
              </p>
              <time className="shrink-0 text-sm text-faint" dateTime={r.at}>
                {formatDateTime(r.at)}
              </time>
            </div>
          </li>
        ))}
      </ol>
    </Panel>
  );
}
