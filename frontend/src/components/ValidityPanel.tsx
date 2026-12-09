import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";
import { fetchValidity, type Validity } from "../journey";
import { ErrorText, Panel, Pill, formatDate, type Tone } from "./ui";

const STATUS: Record<Validity["status"], { label: string; tone: Tone }> = {
  valid: { label: "Valid", tone: "pass" },
  expiring: { label: "Expiring soon", tone: "review" },
  expired: { label: "Expired", tone: "fail" },
  unreadable: { label: "Check by eye", tone: "review" },
};

/** How long each certificate stays valid. A date that couldn't be read reliably is never shown
 * as valid: it says so and links to the page where the reader looked. */
export default function ValidityPanel({ applicationId }: { applicationId: string }) {
  const { data, isLoading, error } = useQuery({
    queryKey: ["document-validity", applicationId],
    queryFn: () => fetchValidity(applicationId),
  });

  return (
    <Panel title="Document validity">
      {isLoading ? (
        <p className="px-5 py-4 text-sm text-muted" role="status">
          Checking certificate dates…
        </p>
      ) : error ? (
        <div className="px-5 py-4">
          <ErrorText>Certificate dates could not be loaded.</ErrorText>
        </div>
      ) : !data || data.length === 0 ? (
        <p className="px-5 py-4 text-sm text-muted">
          No certificate with a validity date has been uploaded yet. Dates appear here once a document has
          been read.
        </p>
      ) : (
        <ul className="divide-y">
          {data.map((v) => (
            <li key={v.document_id} className="flex flex-wrap items-start justify-between gap-x-4 gap-y-2 px-5 py-3.5">
              <div className="min-w-0 flex-1">
                <p className="font-bold">{v.label}</p>
                <p className="truncate text-[13px] text-muted">{v.filename}</p>
                <p className="mt-1 text-sm">{v.note}</p>
                <Link
                  to={`/documents/${v.document_id}${v.fact_id ? `?fact=${v.fact_id}` : ""}`}
                  className="mt-1 inline-block text-sm font-bold text-link underline underline-offset-2 hover:text-ink-hover"
                >
                  {v.fact_id ? "See the date in the document" : "Open the document"}
                </Link>
              </div>
              <div className="flex flex-col items-end gap-1">
                <Pill tone={STATUS[v.status].tone}>{STATUS[v.status].label}</Pill>
                {v.valid_until && (
                  <span className="text-[13px] text-muted">until {formatDate(`${v.valid_until}T00:00:00`)}</span>
                )}
              </div>
            </li>
          ))}
        </ul>
      )}
    </Panel>
  );
}
