import { useQuery } from "@tanstack/react-query";
import { fetchNextAction } from "../journey";
import { DueChip, ErrorText, Panel, Pill, ownerLabel } from "./ui";

const KIND = {
  act: { label: "Your turn", tone: "info" },
  wait: { label: "Waiting", tone: "neutral" },
  done: { label: "Nothing more to do", tone: "pass" },
} as const;

/** Where the case stands in one glance: who holds it, what must happen next, by when. Written for
 * the viewer: an institution hears what to do, or that AICTE is working; staff hear their step. */
export default function NextActionCard({ applicationId }: { applicationId: string }) {
  const { data, isLoading, error } = useQuery({
    queryKey: ["next-action", applicationId],
    queryFn: () => fetchNextAction(applicationId),
  });

  return (
    <Panel title="What happens next">
      {isLoading ? (
        <p className="px-5 py-4 text-sm text-muted" role="status">
          Working out the next step…
        </p>
      ) : error || !data ? (
        <div className="px-5 py-4">
          <ErrorText>The next step could not be loaded. Reload the page to try again.</ErrorText>
        </div>
      ) : (
        <div className="space-y-3 px-5 py-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <Pill tone={KIND[data.kind].tone}>{KIND[data.kind].label}</Pill>
            <span className="text-[13px] text-muted">
              With {ownerLabel(data.owner.role).toLowerCase()}
              {data.owner.name ? `, ${data.owner.name}` : ""}
            </span>
          </div>
          <p className="text-[1.0625rem] leading-snug font-bold">{data.action}</p>
          {data.detail && <p className="text-sm whitespace-pre-line text-muted">{data.detail}</p>}
          {data.due_at && data.kind !== "done" && (
            <div>
              <DueChip due={data.due_at} />
            </div>
          )}
          {data.blocking.length > 0 && (
            <div className="border-t pt-3">
              <p className="text-[13px] font-bold">Still to do first</p>
              <ul className="mt-1 list-disc space-y-0.5 pl-5 text-[13px] text-muted">
                {data.blocking.map((b) => (
                  <li key={b}>{b}</li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}
    </Panel>
  );
}
