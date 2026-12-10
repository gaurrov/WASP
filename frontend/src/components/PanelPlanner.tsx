import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { ApiError } from "../api";
import type { ApplicationDetail } from "../applications";
import {
  ELIMINATED_LABELS,
  confirmPanel,
  dropMember,
  fetchPanel,
  suggestPanel,
  type PlanResult,
  type PlannedMember,
} from "../panels";
import { Button, ErrorText, Field, Notice, Pill, inputClass, regionName, textareaClass } from "./ui";

const todayIso = () => new Date().toISOString().slice(0, 10);

const DISCIPLINE_TEXT = { exact: "exact match", allied: "allied discipline", none: "no match" };

function reasonLines(m: PlannedMember): string[] {
  const r = m.reasons;
  return [
    r.same_region ? `Same region (${regionName(r.region)})` : `Region: ${regionName(r.region)}`,
    `Discipline: ${DISCIPLINE_TEXT[r.discipline]}`,
    `Load ${r.load} of ${r.max_load} this month`,
  ];
}

function violationsOf(error: unknown): string[] {
  if (!(error instanceof ApiError)) return [];
  const detail = error.detail as { violations?: string[] } | undefined;
  return detail?.violations ?? [];
}

/** Plans a visit panel for a case in the EVC review stage. Suggests, shows why, and a person
 * confirms: the confirm button is the only decision, and the hard rules are checked again there. */
export default function PanelPlanner({ app, onDone }: { app: ApplicationDetail; onDone: () => void }) {
  const queryClient = useQueryClient();
  const [visitDate, setVisitDate] = useState("");
  const [plan, setPlan] = useState<PlanResult | null>(null);
  const [chosen, setChosen] = useState<PlannedMember[]>([]);
  const [notes, setNotes] = useState("");
  const current = useQuery({
    queryKey: ["panel", app.id],
    queryFn: () => fetchPanel(app.id),
  });
  const panel = current.data?.panel ?? null;

  const refresh = () => {
    for (const key of ["panel", "milestones", "workflow", "application", "journey", "next-action"]) {
      queryClient.invalidateQueries({ queryKey: [key] });
    }
  };

  const suggest = useMutation({
    mutationFn: () => suggestPanel(app.id, { visit_date: visitDate }),
    onSuccess: (res) => {
      setPlan(res);
      setChosen(res.suggestion?.members ?? []);
    },
  });

  const confirm = useMutation({
    mutationFn: () =>
      confirmPanel(app.id, {
        visit_date: visitDate,
        expert_ids: chosen.map((m) => m.id),
        notes: notes.trim() || null,
      }),
    onSuccess: () => {
      refresh();
      onDone();
    },
  });

  const drop = useMutation({
    mutationFn: (expertId: string) => dropMember(app.id, expertId, "Marked unavailable by the committee"),
    onSuccess: (res, expertId) => {
      setPlan(res);
      setVisitDate(res.visit_date);
      const kept = chosen.filter((m) => m.id !== expertId);
      const replacement = res.suggestion?.members.filter((m) => !m.kept) ?? [];
      setChosen([...kept, ...replacement]);
      refresh();
    },
  });

  const swap = (alternate: PlannedMember, outId: string) =>
    setChosen((list) => list.map((m) => (m.id === outId ? { ...alternate, kept: false } : m)));

  const violations = violationsOf(confirm.error);
  const ready = !!visitDate && chosen.length > 0;

  return (
    <div className="mt-3 space-y-4 rounded-[var(--radius-control)] border bg-paper p-4">
      {panel && (
        <div className="space-y-2">
          <p className="text-sm font-bold">Confirmed panel</p>
          <ul className="space-y-1.5 text-[15px]">
            {panel.members.map((m) => (
              <li key={m.expert_id} className="flex flex-wrap items-center justify-between gap-2">
                <span>
                  {m.name}
                  {m.status === "dropped" && (
                    <span className="text-muted"> (unavailable: {m.dropped_reason})</span>
                  )}
                </span>
                {m.status === "active" && app.status === "evc_review" && (
                  <Button
                    size="sm"
                    variant="ghost"
                    aria-label={`Mark ${m.name} unavailable`}
                    onClick={() => drop.mutate(m.expert_id)}
                    disabled={drop.isPending}
                  >
                    Mark unavailable
                  </Button>
                )}
              </li>
            ))}
          </ul>
          {drop.error && <ErrorText>{drop.error.message}</ErrorText>}
        </div>
      )}

      <Field label="Visit date">
        <input
          type="date"
          min={todayIso()}
          value={visitDate}
          onChange={(e) => setVisitDate(e.target.value)}
          className={inputClass}
        />
      </Field>
      <Button variant="secondary" disabled={!visitDate || suggest.isPending} onClick={() => suggest.mutate()}>
        {suggest.isPending ? "Suggesting…" : "Suggest panel"}
      </Button>
      {suggest.error && <ErrorText>{suggest.error.message}</ErrorText>}

      {plan?.infeasible && (
        <Notice tone="review" title="No panel fits the hard rules">
          <p>Eligible experts: {plan.infeasible.eligible}. Nothing was relaxed to make a panel.</p>
          <ul className="mt-1 list-disc pl-5">
            {Object.entries(plan.infeasible.eliminated).map(([reason, n]) => (
              <li key={reason}>
                {ELIMINATED_LABELS[reason] ?? reason}: {n}
              </li>
            ))}
            {plan.infeasible.failures.map((f) => (
              <li key={f}>{f}</li>
            ))}
          </ul>
        </Notice>
      )}

      {plan?.suggestion && (
        <div className="space-y-3">
          <div className="flex flex-wrap items-center gap-2">
            <p className="text-sm font-bold">Suggested panel</p>
            <Pill tone="review" title={plan.rules.norm_note}>
              Provisional rules, version {plan.rules.version}
            </Pill>
          </div>
          <ul className="space-y-2">
            {chosen.map((m) => (
              <li key={m.id} className="rounded-[var(--radius-control)] border bg-sheet p-3">
                <p className="font-medium">{m.name}</p>
                <p className="text-sm text-muted">{reasonLines(m).join(" · ")}</p>
              </li>
            ))}
          </ul>
          {plan.suggestion.alternates.length > 0 && (
            <div className="space-y-2">
              <p className="text-sm font-bold">Reserves</p>
              {plan.suggestion.alternates.map((alt) => (
                <AlternateRow key={alt.id} alt={alt} chosen={chosen} onSwap={swap} />
              ))}
            </div>
          )}
          <p className="text-sm text-muted">
            Left out:{" "}
            {Object.entries(plan.suggestion.eliminated)
              .map(([reason, n]) => `${ELIMINATED_LABELS[reason] ?? reason} ${n}`)
              .join(", ") || "nobody"}
            . Hard rules are never relaxed.
          </p>
        </div>
      )}

      {chosen.length > 0 && (
        <Field label="Notes" hint="Optional. Visible to staff only.">
          <textarea rows={2} maxLength={2000} value={notes} onChange={(e) => setNotes(e.target.value)} className={textareaClass} />
        </Field>
      )}
      {violations.length > 0 && (
        <Notice tone="fail" title="This panel breaks a hard rule">
          <ul className="list-disc pl-5">
            {violations.map((v) => (
              <li key={v}>{v}</li>
            ))}
          </ul>
        </Notice>
      )}
      {confirm.error && violations.length === 0 && <ErrorText>{confirm.error.message}</ErrorText>}
      <Button variant="stamp" disabled={!ready || confirm.isPending} onClick={() => confirm.mutate()}>
        {confirm.isPending ? "Confirming…" : "Confirm panel and book visit"}
      </Button>
    </div>
  );
}

function AlternateRow({
  alt,
  chosen,
  onSwap,
}: {
  alt: PlannedMember;
  chosen: PlannedMember[];
  onSwap: (alternate: PlannedMember, outId: string) => void;
}) {
  const [picked, setPicked] = useState("");
  // Falls back to the first current member whenever the picked one has gone from the panel.
  const outId = chosen.some((m) => m.id === picked) ? picked : (chosen[0]?.id ?? "");
  return (
    <div className="flex flex-wrap items-center gap-2 text-[15px]">
      <span>
        {alt.name} <span className="text-muted">({reasonLines(alt).join(", ")})</span>
      </span>
      <select
        aria-label={`Swap ${alt.name} in for`}
        value={outId}
        onChange={(e) => setPicked(e.target.value)}
        className="h-8 rounded-[var(--radius-control)] border border-rule-strong bg-sheet px-2 text-sm"
      >
        {chosen.map((m) => (
          <option key={m.id} value={m.id}>
            {m.name}
          </option>
        ))}
      </select>
      <Button size="sm" onClick={() => onSwap(alt, outId)} disabled={!outId}>
        Swap in for…
      </Button>
    </div>
  );
}
