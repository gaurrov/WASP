import { useQuery } from "@tanstack/react-query";
import { ChevronRight } from "lucide-react";
import { Link } from "react-router";
import { fetchPendingTasks, type TaskGroup, type TaskItem } from "../journey";
import { DueChip, EmptyState, ErrorText, Panel, ownerLabel } from "./ui";

function TaskRow({ item, showInstitution }: { item: TaskItem; showInstitution: boolean }) {
  return (
    <li>
      <Link
        to={item.link}
        className="flex flex-wrap items-center gap-x-4 gap-y-1.5 px-5 py-3.5 transition-colors hover:bg-paper/70"
      >
        <div className="min-w-0 flex-1 basis-60">
          <p className="font-bold">{item.action}</p>
          <p className="truncate text-sm text-muted">
            {showInstitution ? `${item.institution_name}, ` : ""}
            {item.application_label}
            {item.owner.role !== "institution" && item.owner.role !== "none" && (
              <>
                <span className="mx-2 text-rule-strong" aria-hidden>
                  |
                </span>
                With {item.owner.name ?? ownerLabel(item.owner.role).toLowerCase()}
              </>
            )}
          </p>
        </div>
        <DueChip due={item.due_at} />
        <ChevronRight size={16} className="hidden shrink-0 text-faint sm:block" aria-hidden />
      </Link>
    </li>
  );
}

function Group({ group, title, showInstitution }: { group: TaskGroup; title?: string; showInstitution: boolean }) {
  if (group.items.length === 0) return null;
  return (
    <div>
      <h3 className="border-b bg-paper/60 px-5 py-2 text-[13px] font-bold text-muted">
        {title ?? group.label} <span className="font-normal">{group.items.length}</span>
      </h3>
      <ul className="divide-y">
        {group.items.map((i) => (
          <TaskRow key={`${i.application_id}-${i.action}`} item={i} showInstitution={showInstitution} />
        ))}
      </ul>
    </div>
  );
}

/** The caller's pending tasks by urgency. Staff see overdue, due this week, later and what they are
 * waiting on others for. Institutions see what they must do, then what is with AICTE. */
export default function TaskList() {
  const { data, isLoading, error } = useQuery({
    queryKey: ["pending-tasks"],
    queryFn: fetchPendingTasks,
    refetchInterval: 60_000,
  });
  const staff = data?.view === "staff";
  const group = (key: TaskGroup["key"]) => data?.groups.find((g) => g.key === key) ?? { key, label: "", items: [] };

  let body;
  if (isLoading) {
    body = (
      <p className="px-5 py-5 text-sm text-muted" role="status">
        Loading your tasks…
      </p>
    );
  } else if (error || !data) {
    body = (
      <div className="p-5">
        <ErrorText>{error?.message ?? "Your tasks could not be loaded."}</ErrorText>
      </div>
    );
  } else if (data.groups.every((g) => g.items.length === 0)) {
    body = (
      <div className="p-5">
        <EmptyState
          title={staff ? "Nothing is waiting for you." : "You have nothing to do right now."}
          body={
            staff
              ? "Cases appear here when they reach your queue, with the date they are due."
              : "Start an application, or wait for AICTE: you will be told when something is needed."
          }
        />
      </div>
    );
  } else if (staff) {
    body = (
      <>
        <Group group={group("overdue")} showInstitution />
        <Group group={group("due_this_week")} showInstitution />
        <Group group={group("later")} showInstitution />
        <Group group={group("waiting_on_others")} showInstitution />
      </>
    );
  } else {
    const todo: TaskGroup = {
      key: "later",
      label: "What you need to do",
      items: ["overdue", "due_this_week", "later"].flatMap((k) => group(k as TaskGroup["key"]).items),
    };
    body = (
      <>
        <Group group={todo} showInstitution={false} />
        <Group group={group("waiting_on_others")} title="Coming up, with AICTE" showInstitution={false} />
      </>
    );
  }
  return <Panel title={staff ? "Pending tasks" : "What you need to do"}>{body}</Panel>;
}
