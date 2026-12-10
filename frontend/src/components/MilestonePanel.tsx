import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Circle, CircleCheck, CircleDot } from "lucide-react";
import { useState, type FormEvent } from "react";
import { Link } from "react-router";
import type { ApplicationDetail, Workflow } from "../applications";
import { useAuth } from "../auth";
import {
  RECOMMENDATION_LABELS,
  STAGE_TITLES,
  currentItems,
  fetchMilestones,
  recordMilestone,
  uploadReport,
  type Milestone,
  type Milestones,
  type Recommendation,
} from "../milestones";
import { holderBlock } from "./CaseHolder";
import PanelPlanner from "./PanelPlanner";
import { Button, DueChip, ErrorText, Field, Notice, Panel, Pill, formatDate, inputClass, textareaClass } from "./ui";

export function useMilestones(app: ApplicationDetail) {
  return useQuery({
    queryKey: ["milestones", app.id, app.status],
    queryFn: () => fetchMilestones(app.id),
    enabled: app.status !== "draft",
    refetchInterval: false,
  });
}

const todayIso = () => new Date().toISOString().slice(0, 10);

/** The institution's view of the committee stage: when the visit is, and nothing else. */
export function VisitNotice({ app }: { app: ApplicationDetail }) {
  const { data } = useMilestones(app);
  if (app.status !== "evc_review" && app.status !== "sac_shc_review") return null;
  const items = currentItems(data);
  const scheduled = items.find((i) => i.input === "schedule" && i.status === "done");
  const held = items.find((i) => i.input === "occurred" && i.status === "done");
  const noun = app.status === "evc_review" ? "visit" : "hearing";
  const panel = scheduled?.data.panel_size;
  return (
    <Notice tone="info" title={app.status === "evc_review" ? "Expert visit" : "Committee hearing"}>
      {held ? (
        <p>The {noun} has taken place. AICTE is reviewing the committee's findings.</p>
      ) : scheduled ? (
        <p>
          A {noun} is scheduled for <strong>{formatDate(`${scheduled.data.date}T00:00:00`)}</strong>
          {panel ? ` by a panel of ${panel}` : ""}. Keep the original documents ready to show.
        </p>
      ) : (
        <p>The committee will schedule the {noun}. You'll see the date here once it is set.</p>
      )}
    </Notice>
  );
}

/** What the committee recommended. Always labelled advisory: only the competent authority decides. */
export function RecommendationNote({ milestones }: { milestones?: Milestones }) {
  const rec = milestones?.items
    .filter((i) => i.kind === "recommendation" && i.status === "done")
    .sort((a, b) => (a.completed_at ?? "").localeCompare(b.completed_at ?? ""))
    .at(-1);
  if (!rec?.data.value) return null;
  return (
    <div className="rounded-[var(--radius-control)] border bg-paper px-4 py-3 text-sm">
      <p className="font-bold">
        {rec.stage === "sac_shc_review" ? "Committee hearing" : "EVC"} recommendation (advisory)
      </p>
      <p className="mt-0.5">
        <Pill tone="info">{RECOMMENDATION_LABELS[rec.data.value]}</Pill>
        <span className="ml-2 text-muted">
          {rec.completed_by ? `${rec.completed_by}, ` : ""}
          {formatDate(rec.completed_at)}
        </span>
      </p>
      <p className="mt-1.5 whitespace-pre-line">{rec.data.rationale}</p>
      <p className="mt-1.5 text-[13px] text-muted">
        It doesn't decide the case. Approval and rejection stay with a reviewer.
      </p>
    </div>
  );
}

/** Milestones of the committee stage, and the form for the next one. Staff only. */
export default function MilestonePanel({ app, workflow }: { app: ApplicationDetail; workflow?: Workflow }) {
  const { user } = useAuth();
  const { data, isLoading, error } = useMilestones(app);
  const [editing, setEditing] = useState<string | null>(null);

  const stage = data?.stage;
  const items = currentItems(data);
  const earlier = (data?.items ?? []).filter((i) => !items.includes(i));
  if (!data && !isLoading && !error) return null;
  if (data && !stage && data.items.length === 0) return null;

  const blocked = holderBlock(app, user);
  const waiting = workflow?.waiting_for === "reviewer";
  const canAct = !!stage && waiting && !blocked;
  const nextKind = data?.next_kind ?? null;

  const title = stage ? STAGE_TITLES[stage] : "Committee record";
  return (
    <Panel
      id="committee-stage"
      title={stage ? `${title}: milestones` : title}
      actions={
        stage &&
        (data?.complete ? (
          <Pill tone="pass">All recorded</Pill>
        ) : (
          <span className="text-sm text-muted">
            {items.filter((i) => i.status === "done").length} of {items.length} recorded
          </span>
        ))
      }
    >
      {isLoading && <p className="px-5 py-4 text-sm text-muted">Loading milestones…</p>}
      {error && (
        <div className="p-5">
          <ErrorText>{error.message}</ErrorText>
        </div>
      )}

      {stage && (
        <>
          <p className="border-b px-5 py-3 text-sm text-muted">
            Record these in order. The stage can't be advanced until all of them are done. The
            recommendation is advice for the competent authority; it never decides the case.
          </p>
          {blocked && (
            <div className="border-b px-5 py-3 text-sm text-review">{blocked}</div>
          )}
          <ol className="divide-y">
            {items.map((m, i) => {
              const isNext = canAct && m.kind === nextKind;
              const lastDone = m.status === "done" && !items.slice(i + 1).some((n) => n.status === "done");
              const changeable = canAct && lastDone && (m.input === "schedule" || m.input === "report");
              return (
                <MilestoneRow
                  key={m.id}
                  m={m}
                  active={isNext}
                  open={editing === m.kind || isNext}
                  changeable={changeable}
                  onToggle={() => setEditing(editing === m.kind ? null : m.kind)}
                  app={app}
                  onDone={() => setEditing(null)}
                />
              );
            })}
          </ol>
        </>
      )}

      {!stage && items.length === 0 && earlier.length > 0 && (
        <p className="px-5 py-4 text-sm text-muted">
          The case has left its committee stage. What was recorded stays on file below.
        </p>
      )}
      {earlier.length > 0 && (
        <details className="border-t px-5 py-3 text-sm">
          <summary className="cursor-pointer font-bold">Earlier rounds and stages</summary>
          <ul className="mt-2 space-y-2">
            {earlier.map((m) => (
              <li key={m.id} className="text-muted">
                <span className="font-medium text-ink">
                  {STAGE_TITLES[m.stage] ?? m.stage}, round {m.round}: {m.label}
                </span>
                {m.status === "done" ? ` recorded ${formatDate(m.completed_at)}` : " not completed"}
                <MilestoneDetail m={m} />
              </li>
            ))}
          </ul>
        </details>
      )}
    </Panel>
  );
}

function MilestoneRow({
  m,
  active,
  open,
  changeable,
  onToggle,
  app,
  onDone,
}: {
  m: Milestone;
  active: boolean;
  open: boolean;
  changeable: boolean;
  onToggle: () => void;
  app: ApplicationDetail;
  onDone: () => void;
}) {
  const done = m.status === "done";
  const Icon = done ? CircleCheck : active ? CircleDot : Circle;
  return (
    <li className="px-5 py-3.5">
      <div className="flex flex-wrap items-start gap-x-3 gap-y-1">
        <Icon
          size={19}
          className={done ? "text-pass" : active ? "text-ink" : "text-faint"}
          aria-label={done ? "Recorded" : active ? "Next to record" : "Waiting"}
        />
        <div className="min-w-0 flex-1">
          <p className={active ? "font-bold" : done ? "font-bold" : "text-muted"}>{m.label}</p>
          {done && (
            <p className="text-sm text-muted">
              {m.completed_by ? `${m.completed_by}, ` : ""}
              {formatDate(m.completed_at)}
            </p>
          )}
          <MilestoneDetail m={m} />
        </div>
        {!done && m.due_at && <DueChip due={m.due_at} />}
        {changeable && (
          <Button size="sm" variant="ghost" onClick={onToggle} aria-expanded={open}>
            {m.input === "schedule" ? "Reschedule" : "Replace report"}
          </Button>
        )}
      </div>
      {open && (!done || changeable) && (
        <MilestoneForm m={m} app={app} onDone={onDone} initial={done ? m : undefined} />
      )}
    </li>
  );
}

function MilestoneDetail({ m }: { m: Milestone }) {
  if (m.status !== "done") return null;
  const d = m.data;
  return (
    <div className="mt-1 space-y-0.5 text-sm">
      {m.input === "schedule" && d.date && (
        <p>
          {formatDate(`${d.date}T00:00:00`)}, panel: {(d.panel ?? []).join(", ")}
        </p>
      )}
      {m.input === "occurred" && d.date && <p>On {formatDate(`${d.date}T00:00:00`)}</p>}
      {m.input === "report" && d.document_id && (
        <p>
          <Link to={`/documents/${d.document_id}`} className="font-bold text-link underline underline-offset-2 hover:text-ink-hover">
            {d.filename}
          </Link>
        </p>
      )}
      {m.input === "recommendation" && d.value && (
        <p>
          <span className="font-bold">{RECOMMENDATION_LABELS[d.value]}</span>
          <span className="text-muted"> (advisory)</span>
        </p>
      )}
      {m.input === "recommendation" && d.rationale && <p className="whitespace-pre-line text-muted">{d.rationale}</p>}
      {d.notes && <p className="text-muted">{d.notes}</p>}
    </div>
  );
}

function MilestoneForm({ m, app, onDone, initial }: { m: Milestone; app: ApplicationDetail; onDone: () => void; initial?: Milestone }) {
  const queryClient = useQueryClient();
  const prior = initial?.data;
  const [date, setDate] = useState(prior?.date ?? "");
  const [panel, setPanel] = useState((prior?.panel ?? []).join("\n"));
  const [notes, setNotes] = useState(prior?.notes ?? "");
  const [file, setFile] = useState<File | null>(null);
  const [value, setValue] = useState<Recommendation | "">("");
  const [rationale, setRationale] = useState("");

  const dateField: Record<string, string> = {
    visit_scheduled: "visit_date",
    visit_completed: "visited_on",
    hearing_scheduled: "hearing_date",
    hearing_held: "held_on",
  };

  const save = useMutation({
    mutationFn: () => {
      if (m.input === "report") return uploadReport(app.id, file!, notes.trim());
      const body: Record<string, unknown> = { notes: notes.trim() || null };
      if (m.input === "schedule" || m.input === "occurred") body[dateField[m.kind] ?? "date"] = date;
      if (m.input === "schedule") body.panel = panel.split("\n").map((n) => n.trim()).filter(Boolean);
      if (m.input === "recommendation") {
        body.value = value;
        body.rationale = rationale.trim();
        delete body.notes;
      }
      return recordMilestone(app.id, m.kind, body);
    },
    onSuccess: () => {
      for (const key of ["milestones", "workflow", "application", "alerts", "queues", "journey", "next-action", "pending-tasks"]) {
        queryClient.invalidateQueries({ queryKey: [key] });
      }
      onDone();
    },
  });

  const submit = (e: FormEvent) => {
    e.preventDefault();
    save.mutate();
  };
  // A visit is booked only through a confirmed panel, so the names box is never used for it.
  if (m.kind === "visit_scheduled") return <PanelPlanner app={app} onDone={onDone} />;
  const ready =
    m.input === "schedule"
      ? !!date && panel.trim().length > 0
      : m.input === "occurred"
        ? !!date
        : m.input === "report"
          ? !!file
          : !!value && rationale.trim().length >= 20;

  return (
    <form onSubmit={submit} className="mt-3 space-y-3 rounded-[var(--radius-control)] border bg-paper p-4">
      {m.input === "schedule" && (
        <>
          <Field label={m.kind === "visit_scheduled" ? "Visit date" : "Hearing date"}>
            <input type="date" required value={date} onChange={(e) => setDate(e.target.value)} className={inputClass} />
          </Field>
          <Field label="Panel members" hint="One name per line.">
            <textarea
              required
              rows={3}
              value={panel}
              onChange={(e) => setPanel(e.target.value)}
              className={textareaClass}
            />
          </Field>
        </>
      )}
      {m.input === "occurred" && (
        <Field label={m.kind === "visit_completed" ? "Date of the visit" : "Date of the hearing"}>
          <input
            type="date"
            required
            max={todayIso()}
            value={date}
            onChange={(e) => setDate(e.target.value)}
            className={inputClass}
          />
        </Field>
      )}
      {m.input === "report" && (
        <Field label="Visit report" hint="A PDF. Only AICTE staff can open it; the institution can't.">
          <input
            type="file"
            required
            accept="application/pdf,.pdf"
            onChange={(e) => setFile(e.target.files?.[0] ?? null)}
            className="mt-1.5 block w-full text-sm file:mr-3 file:h-9 file:rounded-[var(--radius-control)] file:border file:border-rule-strong file:bg-sheet file:px-3 file:text-sm"
          />
        </Field>
      )}
      {m.input === "recommendation" && (
        <>
          <fieldset>
            <legend className="text-sm font-bold">Recommendation (advisory)</legend>
            <div className="mt-1.5 space-y-1.5">
              {(Object.keys(RECOMMENDATION_LABELS) as Recommendation[]).map((r) => (
                <label key={r} className="flex items-center gap-2 text-[15px]">
                  <input
                    type="radio"
                    name={`recommendation-${m.id}`}
                    value={r}
                    checked={value === r}
                    onChange={() => setValue(r)}
                  />
                  {RECOMMENDATION_LABELS[r]}
                </label>
              ))}
            </div>
          </fieldset>
          <Field
            label="Rationale"
            hint={`${rationale.trim().length} characters. At least 20, so the reviewer can see why.`}
          >
            <textarea
              required
              rows={4}
              minLength={20}
              value={rationale}
              onChange={(e) => setRationale(e.target.value)}
              className={textareaClass}
            />
          </Field>
        </>
      )}
      {m.input !== "recommendation" && (
        <Field label="Notes" hint="Optional.">
          <input value={notes} maxLength={2000} onChange={(e) => setNotes(e.target.value)} className={inputClass} />
        </Field>
      )}
      {save.error && <ErrorText>{save.error.message}</ErrorText>}
      <Button type="submit" variant="primary" disabled={!ready || save.isPending}>
        {save.isPending ? "Saving…" : initial ? "Save changes" : `Record: ${m.label.toLowerCase()}`}
      </Button>
    </form>
  );
}
