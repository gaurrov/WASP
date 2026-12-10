import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useSearchParams } from "react-router";
import {
  attemptDelivery,
  fetchIntegrations,
  fetchNotifications,
  fetchOutbox,
  markAllRead,
  markRead,
  retryDelivery,
  setMailboxOutage,
  type AppNotification,
  type Delivery,
  type DeliveryStatus,
} from "../notifications";
import { useAuth } from "../auth";
import Layout from "../components/Layout";
import {
  Button,
  EmptyState,
  ErrorText,
  Notice,
  PageHeader,
  Panel,
  Pill,
  QueueTabs,
  formatDateTime,
  timeAgo,
  type Tone,
} from "../components/ui";

export default function NotificationsPage() {
  const { user } = useAuth();
  const isAdmin = user?.role === "admin";
  // The tab lives in the URL (?tab=delivery) so it can be linked to and survives a reload.
  const [params, setParams] = useSearchParams();
  const requested = params.get("tab");
  const tab = requested === "delivery" || requested === "integrations" ? requested : "messages";
  const outbox = useQuery({ queryKey: ["outbox"], queryFn: fetchOutbox, enabled: isAdmin, refetchInterval: 10_000 });
  const problems = (outbox.data?.counts.failed ?? 0) + (outbox.data?.counts.dead ?? 0);

  return (
    <Layout>
      <PageHeader
        title="Notifications"
        description="Messages about your cases: what was assigned to you, what changed, and what is due."
      />
      {isAdmin && (
        <QueueTabs
          label="Notification views"
          active={tab}
          onChange={(k) => setParams(k === "messages" ? {} : { tab: k }, { replace: true })}
          tabs={[
            { key: "messages", label: "Messages" },
            { key: "delivery", label: "Delivery", count: problems },
            { key: "integrations", label: "Integrations" },
          ]}
        />
      )}
      {tab === "integrations" && isAdmin && <IntegrationsTab />}
      {tab === "delivery" && isAdmin && <DeliveryTab />}
      {(!isAdmin || tab === "messages") && <Messages />}
    </Layout>
  );
}

// --- Messages ----------------------------------------------------------------------------

function Messages() {
  const queryClient = useQueryClient();
  const { data, isLoading, error } = useQuery({
    queryKey: ["notifications", "list"],
    queryFn: () => fetchNotifications(),
    refetchInterval: 30_000,
  });
  const refresh = () => queryClient.invalidateQueries({ queryKey: ["notifications"] });
  const read = useMutation({ mutationFn: (id: string) => markRead(id), onSuccess: refresh });
  const readAll = useMutation({ mutationFn: markAllRead, onSuccess: refresh });
  const unread = data?.filter((n) => !n.read_at).length ?? 0;

  if (isLoading) {
    return (
      <p className="text-muted" role="status">
        Loading your notifications…
      </p>
    );
  }
  if (error || !data) return <ErrorText>{error?.message ?? "Notifications could not be loaded."}</ErrorText>;
  if (data.length === 0) {
    return (
      <EmptyState
        title="Nothing needs your attention."
        body="When a case is assigned to you, changes stage, or has something due, it appears here."
      />
    );
  }
  return (
    <Panel
      title={unread ? `${unread} unread` : "All read"}
      actions={
        <Button size="sm" disabled={unread === 0 || readAll.isPending} onClick={() => readAll.mutate()}>
          Mark all as read
        </Button>
      }
    >
      <ul className="divide-y">
        {data.map((n) => (
          <Message key={n.id} n={n} onOpen={() => !n.read_at && read.mutate(n.id)} />
        ))}
      </ul>
    </Panel>
  );
}

function Message({ n, onOpen }: { n: AppNotification; onOpen: () => void }) {
  const isUnread = !n.read_at;
  return (
    <li className="flex gap-3 px-5 py-4">
      <span
        className={`mt-2 size-2 shrink-0 rounded-full ${isUnread ? "bg-ink" : "bg-transparent"}`}
        role="img"
        aria-label={isUnread ? "Unread" : "Read"}
      />
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-baseline justify-between gap-x-4">
          <p className={isUnread ? "font-bold" : "font-medium"}>{n.title}</p>
          <time className="text-[13px] text-faint" dateTime={n.created_at} title={formatDateTime(n.created_at)}>
            {timeAgo(n.created_at)}
          </time>
        </div>
        <p className="mt-0.5 text-sm whitespace-pre-line text-muted">{n.body}</p>
        <div className="mt-2 flex flex-wrap gap-4 text-sm">
          {n.link && (
            <Link to={n.link} onClick={onOpen} className="font-bold text-link underline underline-offset-2 hover:text-ink-hover">
              {n.kind === "alert_digest" ? "Open alerts" : "Open the case"}
            </Link>
          )}
          {isUnread && (
            <button onClick={onOpen} className="text-muted hover:text-ink">
              Mark as read
            </button>
          )}
        </div>
      </div>
    </li>
  );
}

// --- Integrations (admin) ----------------------------------------------------------------
const MODE_LABELS: Record<string, string> = { mock: "Mock", off: "Off" };

function IntegrationsTab() {
  const { data, isLoading, error } = useQuery({ queryKey: ["integrations"], queryFn: fetchIntegrations, refetchInterval: 10_000 });
  if (isLoading) return <p className="text-muted" role="status">Loading the integrations…</p>;
  if (error || !data) return <ErrorText>{error?.message ?? "The integrations could not be loaded."}</ErrorText>;

  return (
    <div className="space-y-8">
      <Notice tone="info" title={data.notice}>
        Each adapter runs offline and labels its output mock. Every call is recorded in the audit log.
      </Notice>
      <Panel title="Adapters">
        <ul className="divide-y">
          {data.adapters.map((a) => (
            <li key={a.adapter} className="grid gap-2 px-5 py-4 sm:grid-cols-[1fr_auto_2fr] sm:items-start">
              <p className="font-bold">{a.label}</p>
              <p>
                <Pill tone={a.mode === "off" ? "neutral" : a.mode === "mock" ? "info" : "fail"}>
                  {MODE_LABELS[a.mode] ?? "Not connected"}
                </Pill>
              </p>
              <p className="text-[13px] text-muted">
                {a.last_call
                  ? `Last ${a.last_call.outcome.replaceAll("_", " ")}, ${timeAgo(a.last_call.at)}`
                  : "No calls yet"}
                {a.last_call?.error && <span className="block text-sm text-fail">Last error: {a.last_call.error}</span>}
              </p>
            </li>
          ))}
        </ul>
      </Panel>
    </div>
  );
}

// --- Delivery (admin) --------------------------------------------------------------------

const STATUS_TONE: Record<DeliveryStatus, Tone> = { pending: "neutral", sent: "pass", failed: "review", dead: "fail" };
const COUNT_LABELS: [DeliveryStatus, string][] = [
  ["pending", "Waiting to send"],
  ["failed", "Retrying"],
  ["dead", "Gave up"],
  ["sent", "Sent"],
];

function DeliveryTab() {
  const queryClient = useQueryClient();
  const { data, isLoading, error } = useQuery({ queryKey: ["outbox"], queryFn: fetchOutbox, refetchInterval: 5_000 });
  const refresh = () => queryClient.invalidateQueries({ queryKey: ["outbox"] });
  const retry = useMutation({ mutationFn: (id: string) => retryDelivery(id), onSuccess: refresh });
  const tryNow = useMutation({ mutationFn: (id: string) => attemptDelivery(id), onSuccess: refresh });
  const outage = useMutation({ mutationFn: (broken: boolean) => setMailboxOutage(broken), onSuccess: refresh });

  if (isLoading) {
    return (
      <p className="text-muted" role="status">
        Loading the outbox…
      </p>
    );
  }
  if (error || !data) return <ErrorText>{error?.message ?? "The outbox could not be loaded."}</ErrorText>;

  return (
    <div className="space-y-8">
      {data.outage_simulated && (
        <Notice
          tone="review"
          title="The dev mailbox is switched off"
          action={
            <Button size="sm" onClick={() => outage.mutate(false)} disabled={outage.isPending}>
              Restore the mailbox
            </Button>
          }
        >
          Emails now fail and are retried with longer and longer waits. After {data.max_attempts} attempts a
          delivery gives up and waits here for you to retry it.
        </Notice>
      )}

      <Panel
        title="Outbox"
        actions={
          data.can_simulate_outage &&
          !data.outage_simulated && (
            <Button size="sm" onClick={() => outage.mutate(true)} disabled={outage.isPending}>
              Simulate a mailbox outage
            </Button>
          )
        }
      >
        <dl className="grid grid-cols-2 divide-x divide-y sm:grid-cols-4 sm:divide-y-0">
          {COUNT_LABELS.map(([key, label]) => (
            <div key={key} className="px-5 py-4">
              <dt className="text-sm text-muted">{label}</dt>
              <dd className="mt-1 text-[1.75rem] leading-none font-bold">{data.counts[key]}</dd>
            </div>
          ))}
        </dl>
        <p className="border-t px-5 py-3 text-[13px] text-muted">
          Sending through {data.dev_mailbox_in_use ? "the dev mailbox (nothing leaves this machine)" : data.channels.join(", ")}.{" "}
          {data.backlog > 0 ? `${data.backlog} waiting to go out.` : "Nothing is waiting."}
        </p>
      </Panel>

      <Panel title="Failed and gave up">
        {data.problems.length === 0 ? (
          <p className="px-5 py-4 text-sm text-muted">No failed deliveries. Every message that was queued has been sent.</p>
        ) : (
          <ul className="divide-y">
            {data.problems.map((d) => (
              <li key={d.id} className="flex flex-wrap items-start justify-between gap-3 px-5 py-4">
                <div className="min-w-0 flex-1">
                  <p className="flex flex-wrap items-center gap-2 font-bold">
                    {d.notification_title}
                    <Pill tone={STATUS_TONE[d.status]}>{d.status === "dead" ? "Gave up" : "Retrying"}</Pill>
                  </p>
                  <p className="text-[13px] text-muted">
                    To {d.recipient}, {d.attempts} of {data.max_attempts} attempts used
                    {d.next_attempt_at && d.status === "failed" ? `, next try ${formatDateTime(d.next_attempt_at)}` : ""}
                  </p>
                  {d.last_error && (
                    <p className="mt-1 text-sm text-fail">Last error: {d.last_error}</p>
                  )}
                </div>
                <div className="flex flex-wrap gap-2">
                  {data.can_simulate_outage && d.status === "failed" && (
                    <Button size="sm" disabled={tryNow.isPending} onClick={() => tryNow.mutate(d.id)}>
                      Try now (dev)
                    </Button>
                  )}
                  <Button size="sm" disabled={retry.isPending} onClick={() => retry.mutate(d.id)}>
                    Retry now
                  </Button>
                </div>
              </li>
            ))}
          </ul>
        )}
        {data.can_simulate_outage && data.problems.some((d) => d.status === "failed") && (
          <p className="border-t px-5 py-3 text-[13px] text-muted">
            In dev, "Try now" makes one attempt straight away instead of waiting for the next retry. It counts as
            an attempt, so {data.max_attempts} tries on a broken mailbox end in "Gave up".
          </p>
        )}
        {(retry.error ?? tryNow.error) && (
          <div className="border-t px-5 py-3">
            <ErrorText>{(retry.error ?? tryNow.error)?.message}</ErrorText>
          </div>
        )}
      </Panel>

      {data.skipped.length > 0 && (
        <Panel title="Nobody to tell">
          <ul className="divide-y">
            {data.skipped.map((s, i) => (
              <li key={i} className="px-5 py-3 text-sm">
                <span className="font-bold">{s.title}</span>
                <span className="text-muted">
                  , {s.reason.toLowerCase()} ({formatDateTime(s.created_at)})
                </span>
              </li>
            ))}
          </ul>
        </Panel>
      )}

      {data.dev_mailbox_in_use && (
        <Panel title="Dev mailbox, latest emails">
          {data.mailbox.length === 0 ? (
            <p className="px-5 py-4 text-sm text-muted">No emails yet. They appear here as cases move.</p>
          ) : (
            <ul className="divide-y">
              {data.mailbox.map((d) => (
                <Email key={d.id} d={d} />
              ))}
            </ul>
          )}
        </Panel>
      )}
    </div>
  );
}

function Email({ d }: { d: Delivery }) {
  return (
    <li className="px-5 py-3">
      <details>
        <summary className="flex cursor-pointer flex-wrap items-center gap-x-3 gap-y-1">
          <span className="font-bold">{d.subject}</span>
          <Pill tone={STATUS_TONE[d.status]}>{d.status === "sent" ? "Sent" : d.status === "dead" ? "Gave up" : d.status === "failed" ? "Retrying" : "Waiting"}</Pill>
          <span className="text-[13px] text-muted">to {d.recipient}</span>
        </summary>
        <pre className="mt-2 rounded-[var(--radius-control)] border bg-paper p-3 font-sans text-[13px] whitespace-pre-wrap">
          {d.body}
        </pre>
      </details>
    </li>
  );
}
