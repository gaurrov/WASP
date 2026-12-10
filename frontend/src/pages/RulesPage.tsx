import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Link } from "react-router";
import {
  approveRule,
  fetchRuleCandidates,
  fetchRules,
  humanize,
  proposeRule,
  rejectRule,
  simulateRule,
  verifyRule,
  type Rule,
  type RuleProposal,
  type Severity,
  type Simulation,
} from "../applications";
import { useAuth } from "../auth";
import Layout from "../components/Layout";
import {
  Button,
  ErrorText,
  Field,
  PageHeader,
  Panel,
  Pill,
  formatDateTime,
  inputClass,
  textareaClass,
} from "../components/ui";

const LIVE = ["draft", "reviewed", "approved"];
const SEVERITIES: Severity[] = ["info", "low", "medium", "high", "critical"];

function formatParam(value: unknown, key = ""): string {
  // A ratio reads as 1 : 2 : 6; other lists (e.g. warning days) as 365, 180, 90.
  if (Array.isArray(value)) return value.join(key === "ratio" ? " : " : ", ");
  if (value && typeof value === "object") {
    return Object.entries(value)
      .map(([k, v]) => `${k} ${formatParam(v)}`)
      .join(", ");
  }
  return String(value);
}

/** One family per rule code: its versions, newest first, and the newest live one. */
function familiesOf(rules: Rule[]) {
  const codes = [...new Set(rules.map((r) => r.rule_code))];
  return codes.map((code) => {
    const versions = rules
      .filter((r) => r.rule_code === code)
      .sort((a, b) => b.version - a.version);
    return { versions, current: versions.find((r) => LIVE.includes(r.status)) };
  });
}

/** Changed fields of a proposal, as [label, old, new] rows. */
function diffOf(base: Rule | undefined, change: Rule): [string, string, string][] {
  if (!base) return [];
  const rows: [string, string, string][] = [];
  for (const key of ["title", "severity", "norm_note"] as const) {
    if (base[key] !== change[key]) {
      rows.push([humanize(key), String(base[key] ?? "—"), String(change[key] ?? "—")]);
    }
  }
  for (const key of Object.keys(change.params)) {
    const before = JSON.stringify(base.params[key]);
    const after = JSON.stringify(change.params[key]);
    if (before !== after) {
      rows.push([humanize(key), formatParam(base.params[key], key), formatParam(change.params[key], key)]);
    }
  }
  return rows;
}

export default function RulesPage() {
  const { data: rules = [], isLoading, error } = useQuery({ queryKey: ["rules"], queryFn: fetchRules });
  const families = familiesOf(rules);
  const current = families.flatMap((f) => (f.current ? [{ ...f, current: f.current }] : []));
  const regulatory = current.filter((f) => !f.current.internal);
  const internal = current.filter((f) => f.current.internal);
  const unverified = regulatory.filter((f) => f.current.status !== "approved").length;
  const pending = rules.filter((r) => r.status === "proposed");

  return (
    <Layout>
      <PageHeader
        title="Compliance rules"
        description="The checks run on every submitted application. Rules that encode an AICTE norm stay provisional until someone confirms the norm against the handbook clause."
      />

      {error && <ErrorText>{error.message}</ErrorText>}
      {isLoading && <p className="text-muted">Loading the rules…</p>}
      {!error && !isLoading && (
      <div className="space-y-8">
        {pending.length > 0 && (
          <Panel title="Changes awaiting approval">
            <ul className="divide-y">
              {pending.map((change) => (
                <PendingChange
                  key={change.id}
                  change={change}
                  base={rules.find((r) => r.id === change.based_on_id)}
                />
              ))}
            </ul>
          </Panel>
        )}

        <Panel
          title="AICTE norms"
          actions={
            unverified > 0 ? (
              <Pill tone="review">{unverified} not yet verified</Pill>
            ) : regulatory.length > 0 ? (
              <Pill tone="pass">All verified</Pill>
            ) : null
          }
        >
          <ul className="divide-y">
            {regulatory.map((f) => (
              <RuleRow key={f.current.id} rule={f.current} versions={f.versions} />
            ))}
          </ul>
        </Panel>

        <Panel title="Consistency checks">
          <p className="border-b px-5 py-3 text-sm text-muted">
            These compare an application with itself (declared values against documents, documents
            against each other), so they need no regulatory citation.
          </p>
          <ul className="divide-y">
            {internal.map((f) => (
              <RuleRow key={f.current.id} rule={f.current} versions={f.versions} />
            ))}
          </ul>
        </Panel>
      </div>
      )}

      <p className="mt-6 text-sm text-muted">
        The baseline is defined in{" "}
        <code className="rounded bg-sheet px-1 py-0.5">backend/app/rules/rules.yaml</code>. An
        administrator can propose a change here, and a second administrator approves it; every
        version stays on record.
      </p>
    </Layout>
  );
}

function RuleRow({ rule, versions }: { rule: Rule; versions: Rule[] }) {
  const { user } = useAuth();
  const [open, setOpen] = useState(false);
  const [proposing, setProposing] = useState(false);
  const params = Object.entries(rule.params).filter(([k]) => k !== "label");

  return (
    <li className="px-5 py-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2.5">
            <h3 className="font-bold">{rule.title}</h3>
            {!rule.internal &&
              (rule.status === "approved" ? (
                <Pill tone="stamp">
                  Verified, §{rule.source_section ?? "—"} page {rule.source_page}
                </Pill>
              ) : (
                <span className="rounded-full border border-dashed border-review/60 px-2 py-0.5 text-xs text-review">
                  Not yet verified
                </span>
              ))}
          </div>
          <p className="mt-0.5 text-sm text-faint">
            {rule.rule_code}, version {rule.version}, {rule.severity} severity
          </p>
          {params.length > 0 && (
            <dl className="mt-2 flex flex-wrap gap-x-5 gap-y-1 text-sm">
              {params.map(([k, v]) => (
                <div key={k} className="flex gap-1.5">
                  <dt className="text-muted">{humanize(k)}</dt>
                  <dd className="font-bold">{formatParam(v, k)}</dd>
                </div>
              ))}
            </dl>
          )}
          {rule.norm_note && <p className="mt-2 max-w-3xl text-sm text-ink/80">{rule.norm_note}</p>}
        </div>
        <div className="flex flex-wrap gap-2">
          {user?.role === "admin" && (
            <Button size="sm" onClick={() => setProposing(!proposing)} aria-expanded={proposing}>
              {proposing ? "Close" : "Propose a change"}
            </Button>
          )}
          {!rule.internal && (
            <Button size="sm" onClick={() => setOpen(!open)} aria-expanded={open}>
              {open ? "Close" : "Find clause"}
            </Button>
          )}
        </div>
      </div>
      {open && <Candidates rule={rule} />}
      {proposing && <ProposeForm rule={rule} onDone={() => setProposing(false)} />}
      {versions.length > 1 && <History rule={rule} versions={versions} />}
    </li>
  );
}

function versionState(v: Rule, current: Rule): string {
  if (v.status === "proposed") return "Awaiting approval";
  if (v.status === "rejected") return `Rejected: ${v.decision_reason ?? "no reason given"}`;
  return v.id === current.id ? "Live" : "Superseded";
}

function History({ rule, versions }: { rule: Rule; versions: Rule[] }) {
  return (
    <details className="mt-4 text-sm">
      <summary className="cursor-pointer font-bold text-link underline underline-offset-2">
        Version history
      </summary>
      <ul className="mt-2 divide-y rounded-[var(--radius-control)] border">
        {versions.map((v) => (
          <li key={v.id} className="flex flex-wrap items-center gap-x-3 gap-y-1 px-4 py-2.5">
            <span className="font-bold">Version {v.version}</span>
            <span className="text-muted">{versionState(v, rule)}</span>
            {v.change_reason && <span className="text-muted">Reason: {v.change_reason}</span>}
            {v.decided_at && (
              <span className="text-faint">Decided {formatDateTime(v.decided_at)}</span>
            )}
          </li>
        ))}
      </ul>
    </details>
  );
}

function ProposeForm({ rule, onDone }: { rule: Rule; onDone: () => void }) {
  const queryClient = useQueryClient();
  const [title, setTitle] = useState(rule.title);
  const [severity, setSeverity] = useState<Severity>(rule.severity);
  const [normNote, setNormNote] = useState(rule.norm_note ?? "");
  const [values, setValues] = useState<Record<string, string>>(() =>
    Object.fromEntries(
      Object.entries(rule.params).map(([k, v]) => [
        k,
        typeof v === "number" ? String(v) : JSON.stringify(v),
      ]),
    ),
  );
  const [reason, setReason] = useState("");
  const [parseError, setParseError] = useState<string | null>(null);

  const propose = useMutation({
    mutationFn: (body: RuleProposal) => proposeRule(rule.rule_code, body),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["rules"] });
      onDone();
    },
  });

  function submit(e: FormEvent) {
    e.preventDefault();
    const params: Record<string, unknown> = {};
    try {
      for (const [k, v] of Object.entries(values)) {
        if (typeof rule.params[k] === "number") {
          const n = Number(v);
          if (v.trim() === "" || !Number.isFinite(n)) {
            setParseError(`Enter a finite number for ${humanize(k)}.`);
            return;
          }
          params[k] = n;
        } else {
          params[k] = JSON.parse(v);
        }
      }
    } catch {
      setParseError("Enter valid JSON for the list and nested values.");
      return;
    }
    setParseError(null);
    propose.mutate({ title, severity, norm_note: normNote, params, reason });
  }

  const error = parseError ?? (propose.error ? propose.error.message : null);

  return (
    <form onSubmit={submit} className="mt-4 grid gap-4 rounded-[var(--radius-control)] border bg-paper/60 p-4">
      <p className="text-sm text-muted">
        A change takes effect only after a second administrator approves it. Existing cases keep
        the version they were checked under.
      </p>
      <Field label="Title">
        <input className={inputClass} value={title} onChange={(e) => setTitle(e.target.value)} />
      </Field>
      <Field label="Severity">
        <select
          className={inputClass}
          value={severity}
          onChange={(e) => setSeverity(e.target.value as Severity)}
        >
          {SEVERITIES.map((s) => (
            <option key={s} value={s}>
              {humanize(s)}
            </option>
          ))}
        </select>
      </Field>
      <Field label="Norm note">
        <textarea
          className={textareaClass}
          value={normNote}
          onChange={(e) => setNormNote(e.target.value)}
        />
      </Field>
      {Object.keys(values).map((k) => (
        <Field key={k} label={humanize(k)}>
          {typeof rule.params[k] === "number" ? (
            <input
              className={inputClass}
              type="number"
              min={0}
              value={values[k]}
              onChange={(e) => setValues({ ...values, [k]: e.target.value })}
            />
          ) : (
            <textarea
              className={textareaClass}
              value={values[k]}
              onChange={(e) => setValues({ ...values, [k]: e.target.value })}
            />
          )}
        </Field>
      ))}
      <Field label="Reason" hint="At least 10 characters. The second administrator reads this.">
        <textarea
          className={textareaClass}
          value={reason}
          onChange={(e) => setReason(e.target.value)}
          required
          minLength={10}
        />
      </Field>
      {error && <ErrorText>{error}</ErrorText>}
      <div>
        <Button type="submit" disabled={propose.isPending || reason.trim().length < 10}>
          Propose change
        </Button>
      </div>
    </form>
  );
}

function PendingChange({ change, base }: { change: Rule; base: Rule | undefined }) {
  const { user } = useAuth();
  const queryClient = useQueryClient();
  const [reason, setReason] = useState("");
  const [result, setResult] = useState<Simulation | null>(null);
  const isProposer = user?.id === change.proposed_by;
  const refresh = () => queryClient.invalidateQueries({ queryKey: ["rules"] });

  const simulate = useMutation({ mutationFn: () => simulateRule(change.id), onSuccess: setResult });
  const approve = useMutation({ mutationFn: () => approveRule(change.id, reason), onSuccess: refresh });
  const reject = useMutation({ mutationFn: () => rejectRule(change.id, reason), onSuccess: refresh });
  const error = approve.error ?? reject.error ?? simulate.error;
  const diff = diffOf(base, change);

  return (
    <li className="px-5 py-4">
      <div className="flex flex-wrap items-center gap-2.5">
        <h3 className="font-bold">{change.title}</h3>
        <Pill tone="info">
          {change.rule_code}, version {change.version}
        </Pill>
      </div>
      <p className="mt-0.5 text-sm text-faint">
        {isProposer ? "Proposed by you" : "Proposed by another administrator"}
        {change.proposed_at && `, ${formatDateTime(change.proposed_at)}`}
      </p>
      {change.change_reason && <p className="mt-2 text-sm text-ink/80">{change.change_reason}</p>}
      {diff.length > 0 && (
        <table className="mt-3 w-full text-sm">
          <tbody>
            {diff.map(([label, before, after]) => (
              <tr key={label} className="border-t">
                <th className="py-1.5 pr-4 text-left font-medium text-muted">{label}</th>
                <td className="py-1.5 pr-4">{before}</td>
                <td className="py-1.5 font-bold">→ {after}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      <div className="mt-4 flex flex-wrap gap-2">
        <Button size="sm" onClick={() => simulate.mutate()} disabled={simulate.isPending}>
          Simulate
        </Button>
      </div>
      {result && <SimulationResult result={result} />}

      {isProposer ? (
        <div className="mt-4 grid gap-3">
          <p className="text-sm text-muted">
            Another administrator must approve this. You can withdraw it instead.
          </p>
          <Field label="Reason for withdrawing">
            <textarea
              className={textareaClass}
              value={reason}
              onChange={(e) => setReason(e.target.value)}
            />
          </Field>
          <div>
            <Button
              variant="secondary"
              size="sm"
              onClick={() => reject.mutate()}
              disabled={reason.trim().length < 3 || reject.isPending}
            >
              Withdraw
            </Button>
          </div>
        </div>
      ) : (
        <div className="mt-4 grid gap-3">
          <Field label="Reason">
            <textarea
              className={textareaClass}
              value={reason}
              onChange={(e) => setReason(e.target.value)}
            />
          </Field>
          <div className="flex flex-wrap gap-2">
            <Button
              variant="approve"
              onClick={() => approve.mutate()}
              disabled={reason.trim().length < 3 || approve.isPending}
            >
              Approve change
            </Button>
            <Button
              variant="secondary"
              onClick={() => reject.mutate()}
              disabled={reason.trim().length < 3 || reject.isPending}
            >
              Reject
            </Button>
          </div>
        </div>
      )}
      {error && (
        <div className="mt-3">
          <ErrorText>{error.message}</ErrorText>
        </div>
      )}
    </li>
  );
}

function SimulationResult({ result }: { result: Simulation }) {
  const transitions = Object.entries(result.transitions);
  return (
    <div className="mt-4 rounded-[var(--radius-control)] border bg-paper/60 p-4 text-sm">
      <p className="font-bold">
        {transitions.length === 0
          ? "No cases to compare yet."
          : transitions.map(([k, n]) => `${k.replace("->", " → ")}: ${n}`).join(", ")}
      </p>
      <p className="mt-1 text-muted">
        Cases already evaluated keep the version they were checked under; this shows what the
        change does to cases like them.
      </p>
      {result.truncated && <p className="mt-2 text-muted">Showing the first 500 cases.</p>}
      {result.cases.length > 0 && (
        <table className="mt-3 w-full">
          <thead className="text-left text-muted">
            <tr>
              <th className="py-1 pr-4 font-medium">Case</th>
              <th className="py-1 pr-4 font-medium">Status</th>
              <th className="py-1 font-medium">Reason</th>
            </tr>
          </thead>
          <tbody>
            {result.cases.map((c) => (
              <tr key={c.application_id} className="border-t align-top">
                <td className="py-1.5 pr-4">
                  {humanize(c.application_type)}, {c.academic_year}
                </td>
                <td className="py-1.5 pr-4 whitespace-nowrap">
                  {humanize(c.base_status)} → {humanize(c.draft_status)}
                </td>
                <td className="py-1.5">{c.draft_reason}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}

function Candidates({ rule }: { rule: Rule }) {
  const { user } = useAuth();
  const queryClient = useQueryClient();
  const { data: hits, isLoading } = useQuery({
    queryKey: ["rule-candidates", rule.id],
    queryFn: () => fetchRuleCandidates(rule.id),
  });
  const verify = useMutation({
    mutationFn: (chunkId: string) => verifyRule(rule.id, chunkId),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["rules"] }),
  });

  if (isLoading) return <p className="mt-4 text-sm text-muted">Searching the handbook…</p>;
  if (!hits?.length) {
    return (
      <p className="mt-4 rounded-[var(--radius-control)] bg-paper px-4 py-3 text-sm">
        No matching passages. Upload the Approval Process Handbook on the{" "}
        <Link to="/handbook" className="font-bold text-link underline underline-offset-2 hover:text-ink-hover">
          Handbook
        </Link>{" "}
        page first.
      </p>
    );
  }
  return (
    <div className="mt-4 space-y-3">
      <p className="text-sm text-muted">
        Verify only a passage that states the norm above. If the handbook says something different,
        propose a new rule version instead.
      </p>
      {hits.map((h) => (
        <div key={h.chunk_id} className="rounded-[var(--radius-control)] border bg-paper/60 p-4">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <p className="font-bold">
              {h.source_title} {h.source_version}
              {h.section && `, §${h.section}`}
              {h.heading && ` ${h.heading}`}
              {h.page && `, page ${h.page}`}
            </p>
            {user?.role === "admin" && (
              <Button size="sm" variant="primary" onClick={() => verify.mutate(h.chunk_id)} disabled={verify.isPending}>
                Verify with this clause
              </Button>
            )}
          </div>
          <p className="mt-2 text-sm whitespace-pre-line text-ink/80">{h.text}</p>
          <p className="mt-2 text-xs text-faint">Matched by {h.matched_by.join(" and ")} search</p>
        </div>
      ))}
    </div>
  );
}
