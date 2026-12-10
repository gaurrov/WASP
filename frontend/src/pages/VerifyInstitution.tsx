import { useQuery } from "@tanstack/react-query";
import { Link, useParams } from "react-router";
import PublicShell from "../components/PublicShell";
import { EmptyState, ErrorText, Panel, formatDate } from "../components/ui";
import { fetchPublicInstitution, PublicError } from "../public";

export default function VerifyInstitution() {
  const { aicteId = "" } = useParams();
  const { data, isLoading, error } = useQuery({
    queryKey: ["public", "institution", aicteId],
    queryFn: () => fetchPublicInstitution(aicteId),
    retry: false,
  });
  const notFound = error instanceof PublicError && error.status === 404;

  return (
    <PublicShell>
      <Link to="/verify" className="text-sm font-medium text-link underline underline-offset-2 hover:text-ink-hover">
        Back to search
      </Link>
      {isLoading && (
        <p className="mt-6 text-muted" role="status">
          Loading…
        </p>
      )}
      {notFound && (
        <div className="mt-6">
          <EmptyState
            title="No approved institution has this AICTE ID."
            body="Check the ID and try again. An institution is listed only after one of its applications has been approved."
          />
        </div>
      )}
      {error && !notFound && (
        <div className="mt-6">
          <ErrorText>{error.message}</ErrorText>
        </div>
      )}
      {data && (
        <article className="mt-4">
          <h1 className="text-[1.75rem] leading-tight font-bold sm:text-[2rem]">{data.institution.name}</h1>
          <p className="mt-1 text-muted">
            AICTE ID {data.institution.aicte_id}
            {data.institution.city || data.institution.state
              ? `, ${[data.institution.city, data.institution.state].filter(Boolean).join(", ")}`
              : ""}
          </p>
          <Panel title="Approvals" className="mt-6">
            <ul className="divide-y">
              {data.institution.approvals.map((a, i) => (
                <li key={i} className="px-5 py-4">
                  <p className="text-lg font-bold">{a.application_type}</p>
                  {a.with_conditions && <p className="text-sm text-muted">Approved with conditions</p>}
                  <dl className="mt-1 grid grid-cols-[auto_1fr] gap-x-4 gap-y-0.5 text-sm">
                    {a.programme && (
                      <>
                        <dt className="text-muted">Programme</dt>
                        <dd>{a.programme}</dd>
                      </>
                    )}
                    <dt className="text-muted">Academic year</dt>
                    <dd>{a.academic_year}</dd>
                    <dt className="text-muted">Approved on</dt>
                    <dd>{a.approved_on ? formatDate(a.approved_on) : "Date not recorded"}</dd>
                  </dl>
                </li>
              ))}
            </ul>
          </Panel>
        </article>
      )}
    </PublicShell>
  );
}
