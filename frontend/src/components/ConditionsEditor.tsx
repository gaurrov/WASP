import { Plus, X } from "lucide-react";
import type { ConditionPayload } from "../applications";
import { Button, Field, inputClass, textareaClass } from "./ui";

/** A condition being edited. Converted to the API shape only when the decision is sent. */
export interface ConditionDraft {
  key: string;
  text: string;
  category: ConditionPayload["category"];
  dueMode: "days" | "date";
  dueOn: string;
  withinDays: string;
  evidenceType: string;
  severity: ConditionPayload["severity"];
}

export const MAX_CONDITIONS = 20;

const CATEGORIES: [ConditionPayload["category"], string][] = [
  ["faculty", "Faculty"],
  ["infrastructure", "Infrastructure"],
  ["land", "Land"],
  ["documents", "Documents"],
  ["other", "Other"],
];

export const EVIDENCE: [string, string][] = [
  ["faculty_list", "Faculty list"],
  ["qualification_certificate", "Qualification certificate"],
  ["appointment_letter", "Appointment letter"],
  ["fire_noc", "Fire safety NOC"],
  ["building_certificate", "Building certificate"],
  ["land_document", "Land document"],
  ["lab_inventory", "Lab inventory"],
  ["other", "Other document"],
];

const SEVERITIES: [ConditionPayload["severity"], string][] = [
  ["low", "Low"],
  ["medium", "Medium"],
  ["high", "High"],
];

let keySeq = 0;

export function blankCondition(text = ""): ConditionDraft {
  return {
    key: `condition-${++keySeq}`,
    text,
    category: "other",
    dueMode: "days",
    dueOn: "",
    withinDays: "90",
    evidenceType: "other",
    severity: "medium",
  };
}

export function toPayload(c: ConditionDraft): ConditionPayload {
  return {
    text: c.text.trim(),
    category: c.category,
    due_on: c.dueMode === "date" ? c.dueOn : null,
    within_days: c.dueMode === "days" ? Number(c.withinDays) : null,
    evidence_doc_type: c.evidenceType,
    severity: c.severity,
  };
}

/** Mirrors the API rules so the submit button can wait for a valid set. */
export function conditionsValid(list: ConditionDraft[]): boolean {
  const today = new Date().toISOString().slice(0, 10);
  return (
    list.length > 0 &&
    list.every((c) => {
      const length = c.text.trim().length;
      if (length < 5 || length > 2000) return false;
      if (c.dueMode === "date") return c.dueOn > today;
      const days = Number(c.withinDays);
      return Number.isInteger(days) && days >= 1 && days <= 730;
    })
  );
}

export function ConditionsEditor({
  value,
  onChange,
}: {
  value: ConditionDraft[];
  onChange: (next: ConditionDraft[]) => void;
}) {
  const update = (index: number, patch: Partial<ConditionDraft>) =>
    onChange(value.map((c, i) => (i === index ? { ...c, ...patch } : c)));

  return (
    <div className="space-y-3">
      <p className="text-sm text-muted">
        The institution sees each condition's text, category and due date once you approve. Check the wording first.
      </p>
      {value.map((c, i) => (
        <fieldset key={c.key} className="space-y-3 rounded-[var(--radius-control)] border p-3">
          <legend className="px-1 text-sm font-bold">Condition {i + 1}</legend>
          <Field label="What the institution must provide">
            <textarea
              required
              minLength={5}
              maxLength={2000}
              rows={2}
              value={c.text}
              onChange={(e) => update(i, { text: e.target.value })}
              className={textareaClass}
            />
          </Field>
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Category">
              <select value={c.category} onChange={(e) => update(i, { category: e.target.value as ConditionPayload["category"] })} className={inputClass}>
                {CATEGORIES.map(([v, label]) => (
                  <option key={v} value={v}>
                    {label}
                  </option>
                ))}
              </select>
            </Field>
            <Field label="Evidence the institution uploads">
              <select value={c.evidenceType} onChange={(e) => update(i, { evidenceType: e.target.value })} className={inputClass}>
                {EVIDENCE.map(([v, label]) => (
                  <option key={v} value={v}>
                    {label}
                  </option>
                ))}
              </select>
            </Field>
            <Field label="Due">
              <select value={c.dueMode} onChange={(e) => update(i, { dueMode: e.target.value as "days" | "date" })} className={inputClass}>
                <option value="days">Within a number of days</option>
                <option value="date">On a date</option>
              </select>
            </Field>
            {c.dueMode === "days" ? (
              <Field label="Days allowed" hint="1 to 730">
                <input
                  type="number"
                  min={1}
                  max={730}
                  value={c.withinDays}
                  onChange={(e) => update(i, { withinDays: e.target.value })}
                  className={inputClass}
                />
              </Field>
            ) : (
              <Field label="Due date">
                <input type="date" value={c.dueOn} onChange={(e) => update(i, { dueOn: e.target.value })} className={inputClass} />
              </Field>
            )}
            <Field label="Severity if missed">
              <select value={c.severity} onChange={(e) => update(i, { severity: e.target.value as ConditionPayload["severity"] })} className={inputClass}>
                {SEVERITIES.map(([v, label]) => (
                  <option key={v} value={v}>
                    {label}
                  </option>
                ))}
              </select>
            </Field>
          </div>
          <Button size="sm" variant="ghost" aria-label={`Remove condition ${i + 1}`} onClick={() => onChange(value.filter((_, j) => j !== i))}>
            <X size={14} aria-hidden /> Remove condition
          </Button>
        </fieldset>
      ))}
      <Button size="sm" onClick={() => onChange([...value, blankCondition()])} disabled={value.length >= MAX_CONDITIONS}>
        <Plus size={14} aria-hidden /> Add condition
      </Button>
    </div>
  );
}
