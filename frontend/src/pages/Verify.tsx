import { useQuery } from "@tanstack/react-query";
import { useEffect, useState, type FormEvent } from "react";
import { Link } from "react-router";
import PublicShell from "../components/PublicShell";
import { Button, EmptyState, ErrorText, Field, Panel, formatDate, inputClass } from "../components/ui";
import {
  fetchPublicStats,
  searchInstitutions,
  trackCase,
  type PublicInstitution,
  type PublicTrack,
} from "../public";

const PAGE = 10;
const big = inputClass + " h-12 text-base";

function useDebounced<T>(value: T, ms = 250): T {
  const [v, setV] = useState(value);
  useEffect(() => {
    const t = setTimeout(() => setV(value), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
  return v;
}

export default function Verify() {
  return (
    <PublicShell>
      <h1 className="text-[1.75rem] leading-tight font-bold sm:text-[2rem]">Check an institution's approval</h1>
      <p className="mt-2 max-w-xl text-muted">
        Search by the institution's name or its AICTE ID. Only institutions with an approved application are listed.
      </p>
      <Search />
      <Track />
    </PublicShell>
  );
}

function Search() {
  const [q, setQ] = useState("");
  const [state, setState] = useState("");
  const [offset, setOffset] = useState(0);
  const term = useDebounced(q.trim());
  const stats = useQuery({ queryKey: ["public", "stats"], queryFn: fetchPublicStats });
  const results = useQuery({
    queryKey: ["public", "search", term, state, offset],
    queryFn: () => searchInstitutions({ q: term, state, offset, limit: PAGE }),
    placeholderData: (previous) => previous,
  });
  useEffect(() => setOffset(0), [term, state]);

  return (
    <section aria-labelledby="search-h" className="mt-8">
      <h2 id="search-h" className="sr-only">
        Search institutions
      </h2>
      <form role="search" onSubmit={(e: FormEvent) => e.preventDefault()} className="grid gap-4 sm:grid-cols-[1fr_12rem]">
        <Field label="Institution name or AICTE ID">
          <input
            type="search"
            value={q}
            onChange={(e) => setQ(e.target.value)}
            maxLength={100}
            className={big}
            placeholder="For example ABC Institute"
          />
        </Field>
        <Field label="State">
          <select value={state} onChange={(e) => setState(e.target.value)} className={big}>
            <option value="">All states</option>
            {stats.data?.by_state.map((s) => (
              <option key={s.state} value={s.state}>
                {s.state} ({s.institutions})
              </option>
            ))}
          </select>
        </Field>
      </form>

      <div className="mt-6" aria-live="polite">
        {results.isLoading && <p className="text-muted">Searching…</p>}
        {results.error && <ErrorText>{results.error.message}</ErrorText>}
        {results.data && results.data.items.length === 0 && (
          <EmptyState
            title="No approved institution matches."
            body="Check the spelling or the AICTE ID. An institution appears here only after one of its applications has been approved."
          />
        )}
        {results.data && results.data.items.length > 0 && (
          <>
            <p className="mb-2 text-sm text-muted">
              {results.data.total} approved {results.data.total === 1 ? "institution" : "institutions"}
              {stats.data ? ` of ${stats.data.approved_institutions} in this demonstration` : ""}
            </p>
            <ul className="divide-y rounded-[var(--radius-panel)] border bg-sheet">
              {results.data.items.map((i) => (
                <Row key={i.aicte_id} i={i} />
              ))}
            </ul>
            {results.data.total > PAGE && (
              <nav aria-label="Pages of results" className="mt-4 flex items-center justify-between gap-3">
                <Button disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>
                  Previous
                </Button>
                <span className="text-sm text-muted">
                  {offset + 1} to {Math.min(offset + PAGE, results.data.total)} of {results.data.total}
                </span>
                <Button disabled={offset + PAGE >= results.data.total} onClick={() => setOffset(offset + PAGE)}>
                  Next
                </Button>
              </nav>
            )}
          </>
        )}
      </div>
    </section>
  );
}

function Row({ i }: { i: PublicInstitution }) {
  return (
    <li className="px-5 py-4">
      <Link
        to={`/verify/${encodeURIComponent(i.aicte_id)}`}
        className="text-lg font-bold text-link underline underline-offset-2 hover:text-ink-hover"
      >
        {i.name}
      </Link>
      <p className="text-sm text-muted">
        AICTE ID {i.aicte_id}
        {i.city || i.state ? `, ${[i.city, i.state].filter(Boolean).join(", ")}` : ""}
      </p>
      <p className="mt-1 text-sm">
        {i.approvals.length} {i.approvals.length === 1 ? "approval" : "approvals"}, latest {i.approvals[0]?.academic_year}
      </p>
    </li>
  );
}

// --- Track an application ----------------------------------------------------------------

function Track() {
  const [reference, setReference] = useState("");
  const [aicteId, setAicteId] = useState("");
  const [result, setResult] = useState<PublicTrack | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const onSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    setResult(null);
    try {
      setResult(await trackCase(reference.trim(), aicteId.trim()));
    } catch (err) {
      setError(err instanceof Error ? err.message : "The application could not be looked up.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <section aria-labelledby="track-h" className="mt-12">
      <Panel>
        <div className="px-5 py-5">
          <h2 id="track-h" className="text-xl font-bold">
            Track an application
          </h2>
          <p className="mt-1 text-muted">
            For applicants. Enter the reference from your case file and your institution's AICTE ID. You will see which
            step the application has reached, and nothing else.
          </p>
          <form onSubmit={onSubmit} className="mt-5 grid gap-4 sm:grid-cols-2">
            <Field label="Case reference" hint="For example EoA/2026-27/2944A6">
              <input required value={reference} onChange={(e) => setReference(e.target.value)} className={big} />
            </Field>
            <Field label="AICTE ID" hint="For example 1-DEMO-0001">
              <input required value={aicteId} onChange={(e) => setAicteId(e.target.value)} className={big} />
            </Field>
            <div className="sm:col-span-2">
              <Button type="submit" variant="primary" disabled={busy}>
                {busy ? "Looking up…" : "Track application"}
              </Button>
            </div>
          </form>
          <div className="mt-5" aria-live="polite">
            {error && <ErrorText>{error}</ErrorText>}
            {result && <Stages track={result} />}
          </div>
        </div>
      </Panel>
    </section>
  );
}

function Stages({ track }: { track: PublicTrack }) {
  return (
    <div>
      <p className="font-bold">
        Current step: {track.stage}
        <span className="font-normal text-muted">, last updated {formatDate(track.last_updated)}</span>
      </p>
      <ol aria-label="Steps" className="mt-3 space-y-2">
        {track.stages.map((s, i) => {
          const done = i < track.stage_index;
          const current = i === track.stage_index;
          return (
            <li key={s} aria-current={current ? "step" : undefined} className="flex items-center gap-3">
              <span
                aria-hidden
                className={`size-3.5 shrink-0 rounded-full border-2 ${
                  done ? "border-pass bg-pass" : current ? "border-ink bg-ink" : "border-rule-strong bg-sheet"
                }`}
              />
              <span className={current ? "font-bold" : done ? "" : "text-faint"}>
                {s}
                <span className="sr-only">{done ? ", done" : current ? ", current step" : ", not reached yet"}</span>
              </span>
            </li>
          );
        })}
      </ol>
    </div>
  );
}
