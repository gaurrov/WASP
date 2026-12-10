import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import {
  fetchUndertakings,
  reviewUndertaking,
  uploadDocument,
  type ApplicationDetail,
  type Undertaking,
} from "../applications";
import { useAuth } from "../auth";
import { EVIDENCE } from "./ConditionsEditor";
import { useInvalidateCase } from "./WorkflowPanel";
import { Button, DueChip, ErrorText, FileButton, Panel, Pill, formatDate, textareaClass, type Tone } from "./ui";

const STATE: Record<Undertaking["state"], { label: string; tone: Tone }> = {
  open: { label: "Open", tone: "neutral" },
  overdue: { label: "Overdue", tone: "fail" },
  submitted: { label: "Evidence to review", tone: "review" },
  accepted: { label: "Accepted", tone: "pass" },
  waived: { label: "Waived", tone: "neutral" },
};

const CATEGORY: Record<string, string> = {
  faculty: "Faculty",
  infrastructure: "Infrastructure",
  land: "Land",
  documents: "Documents",
  other: "Other",
};

const evidenceLabel = (value: string) => Object.fromEntries(EVIDENCE)[value] ?? value;

/** The conditions of an approval and their evidence. Accepting, sending back and waiving never
 * change the application's decision: it stays approved. */
export default function UndertakingsPanel({ app }: { app: ApplicationDetail }) {
  const { user } = useAuth();
  const queryClient = useQueryClient();
  const invalidate = useInvalidateCase(app.id);
  const [open, setOpen] = useState<{ id: string; outcome: "reject" | "waive" } | null>(null);
  const [note, setNote] = useState("");
  const [error, setError] = useState<string | null>(null);

  const { data: items = [] } = useQuery({
    queryKey: ["undertakings", app.id],
    queryFn: () => fetchUndertakings(app.id),
  });

  const refresh = () => {
    invalidate();
    queryClient.invalidateQueries({ queryKey: ["undertakings", app.id] });
  };

  const evidence = useMutation({
    mutationFn: ({ id, file }: { id: string; file: File }) =>
      uploadDocument(app.id, file, { undertakingId: id }),
    onSuccess: () => {
      setError(null);
      refresh();
    },
    onError: (e) => setError(e.message),
  });

  const review = useMutation({
    mutationFn: ({ id, outcome, text }: { id: string; outcome: "accept" | "reject" | "waive"; text: string }) =>
      reviewUndertaking(app.id, id, outcome, text),
    onSuccess: () => {
      setOpen(null);
      setNote("");
      setError(null);
      refresh();
    },
    onError: (e) => setError(e.message),
  });

  if (items.length === 0) return null;
  const isInstitution = user?.role === "institution";
  const canReview = user?.role === "reviewer" || user?.role === "admin" || user?.role === "competent_authority";
  const canWaive = user?.role === "competent_authority";

  return (
    <Panel title="Conditions of approval">
      <ul className="divide-y">
        {items.map((u) => {
          const closed = u.state === "accepted" || u.state === "waived";
          const awaitingEvidence = u.state === "open" || u.state === "overdue";
          return (
            <li key={u.id} className="space-y-2 px-5 py-4">
              <div className="flex flex-wrap items-center gap-2">
                <Pill tone={STATE[u.state].tone}>{STATE[u.state].label}</Pill>
                {closed ? (
                  <span className="text-sm text-muted">Due {formatDate(u.due_at)}</span>
                ) : (
                  <DueChip due={u.due_at} />
                )}
                <span className="text-[13px] text-muted">
                  {CATEGORY[u.category] ?? u.category} · Evidence: {evidenceLabel(u.evidence_doc_type)} · {u.severity} severity if missed
                </span>
              </div>
              <p className="text-sm">{u.text}</p>
              {awaitingEvidence && u.review_note && (
                <p className="text-sm text-fail">Sent back: {u.review_note}</p>
              )}
              {u.review_note && !awaitingEvidence && <p className="text-sm text-muted">Note: {u.review_note}</p>}

              {isInstitution && awaitingEvidence && (
                <FileButton
                  disabled={evidence.isPending}
                  onFiles={(e) => {
                    const file = e.target.files?.[0];
                    if (file) evidence.mutate({ id: u.id, file });
                    e.target.value = "";
                  }}
                >
                  Upload evidence
                </FileButton>
              )}

              {canReview && u.state === "submitted" && (
                <div className="flex flex-wrap gap-2">
                  <Button size="sm" variant="stamp" disabled={review.isPending} onClick={() => review.mutate({ id: u.id, outcome: "accept", text: "" })}>
                    Accept evidence
                  </Button>
                  <Button size="sm" onClick={() => setOpen({ id: u.id, outcome: "reject" })}>
                    Send back…
                  </Button>
                </div>
              )}
              {canWaive && (u.state === "submitted" || awaitingEvidence) && (
                <div>
                  <Button size="sm" onClick={() => setOpen({ id: u.id, outcome: "waive" })}>
                    Waive condition…
                  </Button>
                </div>
              )}

              {open?.id === u.id && (
                <form
                  className="space-y-2 border-t pt-3"
                  onSubmit={(e) => {
                    e.preventDefault();
                    review.mutate({ id: u.id, outcome: open.outcome, text: note.trim() });
                  }}
                >
                  <label className="block">
                    <span className="text-sm font-bold">
                      {open.outcome === "reject" ? "Why the evidence is not enough" : "Why this condition is waived"}
                    </span>
                    <textarea
                      required
                      minLength={5}
                      rows={3}
                      value={note}
                      onChange={(e) => setNote(e.target.value)}
                      className={textareaClass}
                    />
                  </label>
                  <div className="flex gap-2">
                    <Button type="submit" size="sm" variant={open.outcome === "reject" ? "danger" : "stamp"} disabled={review.isPending || note.trim().length < 5}>
                      {open.outcome === "reject" ? "Send back to the institution" : "Waive condition"}
                    </Button>
                    <Button size="sm" variant="ghost" onClick={() => setOpen(null)}>
                      Cancel
                    </Button>
                  </div>
                </form>
              )}
            </li>
          );
        })}
      </ul>
      {error && (
        <div className="px-5 pb-4">
          <ErrorText>{error}</ErrorText>
        </div>
      )}
    </Panel>
  );
}
