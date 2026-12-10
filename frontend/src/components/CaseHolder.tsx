import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import {
  assignCase,
  claimCase,
  fetchStaff,
  unassignCase,
  type ApplicationSummary,
} from "../applications";
import { canReview, type User } from "../api";
import { useAuth } from "../auth";
import { Button, ErrorText, inputClass, ownerLabel } from "./ui";

const STAFF_OWNERS = ["reviewer", "committee_officer", "competent_authority"];

/** Assignment is ownership. When someone else holds the case, the server refuses stage-owner
 * actions from everyone but them and administrators; this is the matching explanation. */
export function holderBlock(app: ApplicationSummary, user?: User | null): string | null {
  const holder = app.assigned_to;
  if (!user || !holder || holder.user_id === user.id || user.role === "admin") return null;
  return `${holder.name} holds this case, so only they or an administrator can act on it. A reviewer can reassign it first.`;
}

/** Claim, assign and release for one case. Permissions are enforced by the server; this only
 * hides controls the signed-in role could not use. */
export function CaseHolderControls({ app, layout = "row" }: { app: ApplicationSummary; layout?: "row" | "stack" }) {
  const { user } = useAuth();
  const queryClient = useQueryClient();
  const [assigning, setAssigning] = useState(false);
  const [assignee, setAssignee] = useState("");
  const [note, setNote] = useState("");

  const staffOwned = STAFF_OWNERS.includes(app.owner.role);
  const mayHold = !!user && staffOwned && (user.role === "admin" || user.role === app.owner.role);
  const mayAssign = canReview(user?.role) && staffOwned;
  const mine = !!user && app.owner.user_id === user.id;

  const { data: staff = [] } = useQuery({
    queryKey: ["staff"],
    queryFn: fetchStaff,
    enabled: assigning && mayAssign,
  });
  const candidates = staff.filter((u) => u.role === app.owner.role || u.role === "admin");

  const done = () => {
    setAssigning(false);
    setAssignee("");
    setNote("");
    for (const key of ["queues", "applications", "application", "workflow", "journey", "next-action", "pending-tasks"]) {
      queryClient.invalidateQueries({ queryKey: [key] });
    }
  };
  const claim = useMutation({ mutationFn: () => claimCase(app.id), onSuccess: done });
  const release = useMutation({ mutationFn: () => unassignCase(app.id), onSuccess: done });
  const assign = useMutation({ mutationFn: () => assignCase(app.id, assignee, note.trim()), onSuccess: done });
  const error = claim.error ?? release.error ?? assign.error;

  if (!staffOwned) return null;
  const onAssign = (e: FormEvent) => {
    e.preventDefault();
    assign.mutate();
  };
  const busy = claim.isPending || release.isPending || assign.isPending;
  const who = app.institution_name;

  return (
    <div className={layout === "row" ? "flex flex-col items-start gap-1.5" : "space-y-2"}>
      <div className="flex flex-wrap gap-1.5">
        {mayHold && !app.owner.user_id && (
          <Button size="sm" variant="primary" disabled={busy} onClick={() => claim.mutate()} aria-label={`Claim ${who}`}>
            Claim
          </Button>
        )}
        {mayAssign && !assigning && (
          <Button size="sm" disabled={busy} onClick={() => setAssigning(true)} aria-label={`Assign ${who}`}>
            {app.owner.user_id ? "Reassign" : "Assign"}
          </Button>
        )}
        {app.owner.user_id && (mine || canReview(user?.role)) && (
          <Button size="sm" variant="ghost" disabled={busy} onClick={() => release.mutate()} aria-label={`Release ${who}`}>
            Release
          </Button>
        )}
      </div>
      {assigning && (
        <form onSubmit={onAssign} className="w-full min-w-56 space-y-2 rounded-[var(--radius-control)] border bg-paper p-3">
          <label className="block text-sm font-bold">
            Assign to
            <select required value={assignee} onChange={(e) => setAssignee(e.target.value)} className={inputClass}>
              <option value="">Choose a {ownerLabel(app.owner.role).toLowerCase()}</option>
              {candidates.map((u) => (
                <option key={u.id} value={u.id}>
                  {u.full_name}
                  {u.role === "admin" ? " (administrator)" : ""}
                </option>
              ))}
            </select>
          </label>
          <label className="block text-sm font-bold">
            Note <span className="font-normal text-muted">optional</span>
            <input value={note} maxLength={500} onChange={(e) => setNote(e.target.value)} className={inputClass} />
          </label>
          <div className="flex gap-2">
            <Button type="submit" size="sm" variant="primary" disabled={!assignee || assign.isPending}>
              {assign.isPending ? "Assigning…" : "Assign"}
            </Button>
            <Button type="button" size="sm" variant="ghost" onClick={() => setAssigning(false)}>
              Cancel
            </Button>
          </div>
        </form>
      )}
      {error && <ErrorText>{error.message}</ErrorText>}
    </div>
  );
}
