import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import Layout from "../components/Layout";
import { fetchExperts, saveExpert, type Expert, type ExpertInput } from "../panels";
import {
  Button,
  ErrorText,
  Field,
  Notice,
  PageHeader,
  Panel,
  Pill,
  inputClass,
  regionName,
  textareaClass,
} from "../components/ui";

// The codes match backend/app/panel_rules.yaml. Changing a discipline means a new rules version.
const DISCIPLINES: [string, string][] = [
  ["cse", "Computer science"],
  ["ece", "Electronics and communication"],
  ["eee", "Electrical and electronics"],
  ["mech", "Mechanical"],
  ["civil", "Civil"],
  ["mba", "Management"],
];

const label = (code: string) => DISCIPLINES.find(([c]) => c === code)?.[1] ?? code;

export default function ExpertsPage() {
  const queryClient = useQueryClient();
  const [q, setQ] = useState("");
  const [editing, setEditing] = useState<Expert | "new" | null>(null);
  const experts = useQuery({ queryKey: ["experts", q], queryFn: () => fetchExperts({ q }) });

  return (
    <Layout>
    <div className="space-y-6">
      <PageHeader
        title="Expert panel"
        description="People who can sit on a visit panel. Experts don't log in; they are emailed when invited. A conflict is declared by institution or by trust name."
        actions={<Button variant="primary" onClick={() => setEditing("new")}>Add expert</Button>}
      />
      <Notice tone="info" title="Conflicts are matched by name for trusts">
        Institutions have no trust field, so a declared trust name is matched against the institution's
        name and the applicant's declared trust, after tidying case and punctuation.
      </Notice>
      <Panel
        title="Experts"
        actions={
          <input
            aria-label="Search experts"
            placeholder="Search by name or email"
            value={q}
            onChange={(e) => setQ(e.target.value)}
            className={inputClass}
          />
        }
      >
        {experts.isPending && <p className="px-5 py-4 text-muted">Loading…</p>}
        {experts.data && (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-[15px]">
              <thead className="text-sm text-muted">
                <tr>
                  <th className="py-2 pl-5 font-medium">Name</th>
                  <th className="py-2 font-medium">Region</th>
                  <th className="py-2 font-medium">Disciplines</th>
                  <th className="py-2 font-medium">Load this month</th>
                  <th className="py-2 font-medium">Active</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {experts.data.map((e) => (
                  <tr key={e.id} className="border-t">
                    <td className="py-2 pl-5">
                      {e.name} <span className="block text-sm text-muted">{e.email}</span>
                    </td>
                    <td className="py-2">{regionName(e.region)}</td>
                    <td className="py-2">{e.disciplines.map(label).join(", ") || "None"}</td>
                    <td className="py-2">{e.load_this_month}</td>
                    <td className="py-2">{e.is_active ? "Yes" : <Pill>Inactive</Pill>}</td>
                    <td className="py-2 pr-5 text-right">
                      <Button size="sm" variant="ghost" onClick={() => setEditing(e)}>
                        Edit
                      </Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            {experts.data.length === 0 && <p className="px-5 py-4 text-muted">No experts match.</p>}
          </div>
        )}
      </Panel>
      {editing && (
        <ExpertDrawer
          key={editing === "new" ? "new" : editing.id}
          expert={editing === "new" ? null : editing}
          onClose={() => setEditing(null)}
          onSaved={() => {
            setEditing(null);
            queryClient.invalidateQueries({ queryKey: ["experts"] });
          }}
        />
      )}
    </div>
    </Layout>
  );
}

function ExpertDrawer({
  expert,
  onClose,
  onSaved,
}: {
  expert: Expert | null;
  onClose: () => void;
  onSaved: () => void;
}) {
  const [name, setName] = useState(expert?.name ?? "");
  const [email, setEmail] = useState(expert?.email ?? "");
  const [state, setState] = useState(expert?.home_state ?? "");
  const [disciplines, setDisciplines] = useState<string[]>(expert?.disciplines ?? []);
  const [coiNames, setCoiNames] = useState((expert?.coi_names ?? []).join("\n"));
  const [coiIds, setCoiIds] = useState((expert?.coi_institution_ids ?? []).join("\n"));
  const [blocked, setBlocked] = useState(expert?.blocked ?? []);
  const [active, setActive] = useState(expert?.is_active ?? true);

  const save = useMutation({
    mutationFn: () => {
      const body: ExpertInput = {
        disciplines,
        coi_names: lines(coiNames),
        coi_institution_ids: lines(coiIds),
        blocked: blocked.filter((b) => b.from && b.to),
        is_active: active,
      };
      if (!expert) Object.assign(body, { name, email, home_state: state });
      return saveExpert(expert?.id ?? null, body);
    },
    onSuccess: onSaved,
  });
  const ready = !!expert || (name.trim().length > 1 && email.includes("@") && state.trim().length > 1);

  const toggle = (code: string) =>
    setDisciplines((list) => (list.includes(code) ? list.filter((c) => c !== code) : [...list, code]));

  return (
    <Panel title={expert ? `Edit ${expert.name}` : "Add expert"}>
      <form
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          save.mutate();
        }}
      >
        {!expert && (
          <div className="grid gap-4 sm:grid-cols-3">
            <Field label="Name">
              <input required value={name} onChange={(e) => setName(e.target.value)} className={inputClass} />
            </Field>
            <Field label="Email">
              <input required type="email" value={email} onChange={(e) => setEmail(e.target.value)} className={inputClass} />
            </Field>
            <Field label="Home state" hint="Sets the AICTE region.">
              <input required value={state} onChange={(e) => setState(e.target.value)} className={inputClass} />
            </Field>
          </div>
        )}
        <fieldset>
          <legend className="text-sm font-bold">Disciplines</legend>
          <div className="mt-1.5 flex flex-wrap gap-4">
            {DISCIPLINES.map(([code, text]) => (
              <label key={code} className="flex items-center gap-2 text-[15px]">
                <input type="checkbox" checked={disciplines.includes(code)} onChange={() => toggle(code)} />
                {text}
              </label>
            ))}
          </div>
        </fieldset>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Conflicting trust names" hint="One per line. Matched by name.">
            <textarea rows={3} value={coiNames} onChange={(e) => setCoiNames(e.target.value)} className={textareaClass} />
          </Field>
          <Field label="Conflicting institution IDs" hint="One per line. Institution ids from the registry.">
            <textarea rows={3} value={coiIds} onChange={(e) => setCoiIds(e.target.value)} className={textareaClass} />
          </Field>
        </div>
        <fieldset className="space-y-2">
          <legend className="text-sm font-bold">Not available</legend>
          {blocked.map((b, i) => (
            <div key={i} className="flex flex-wrap items-center gap-2">
              <input
                type="date"
                aria-label="From"
                value={b.from}
                onChange={(e) => setBlocked(blocked.map((x, j) => (j === i ? { ...x, from: e.target.value } : x)))}
                className={inputClass}
              />
              <input
                type="date"
                aria-label="To"
                value={b.to}
                onChange={(e) => setBlocked(blocked.map((x, j) => (j === i ? { ...x, to: e.target.value } : x)))}
                className={inputClass}
              />
              <Button size="sm" variant="ghost" onClick={() => setBlocked(blocked.filter((_, j) => j !== i))}>
                Remove
              </Button>
            </div>
          ))}
          <Button size="sm" onClick={() => setBlocked([...blocked, { from: "", to: "", reason: "" }])}>
            Add a range
          </Button>
        </fieldset>
        <label className="flex items-center gap-2 text-[15px]">
          <input type="checkbox" checked={active} onChange={(e) => setActive(e.target.checked)} />
          Active
        </label>
        {save.error && <ErrorText>{save.error.message}</ErrorText>}
        <div className="flex gap-2">
          <Button type="submit" variant="primary" disabled={!ready || save.isPending}>
            {save.isPending ? "Saving…" : "Save expert"}
          </Button>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
        </div>
      </form>
    </Panel>
  );
}

const lines = (text: string) => text.split("\n").map((s) => s.trim()).filter(Boolean);
