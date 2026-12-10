import { useState } from "react";
import { Link } from "react-router";

import type { Analytics, RegionStats } from "../applications";

// Pending count relative to the busiest region, in four steps. Colour is never the only signal:
// every cell also states its pending count and its oldest pending case.
const SHADES = ["bg-sheet", "bg-review-soft", "bg-review/30", "bg-review/55"];

function shade(pending: number, max: number) {
  if (pending === 0 || max === 0) return SHADES[0];
  return SHADES[Math.min(3, Math.ceil((pending / max) * 3))];
}

const oldest = (days: number | null) =>
  days === null ? "none" : days < 1 ? "under a day" : days === 1 ? "1 day" : `${days} days`;

export default function RegionHeatmap({ analytics }: { analytics: Analytics }) {
  const [selected, setSelected] = useState<string | null>(null);
  const regions = analytics.by_region;
  const max = Math.max(0, ...regions.map((r) => r.pending));
  const current = regions.find((r) => r.code === selected) ?? null;

  return (
    <div className="space-y-4 p-5">
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        {regions.map((r) => (
          <button
            key={r.code}
            type="button"
            aria-pressed={r.code === selected}
            onClick={() => setSelected(r.code === selected ? null : r.code)}
            className={`rounded-[var(--radius-control)] border p-3 text-left ${shade(r.pending, max)} ${
              r.code === selected ? "ring-2 ring-ink" : ""
            }`}
          >
            <span className="block text-sm font-semibold text-ink">{r.name}</span>
            {r.office && <span className="block text-xs text-ink">{r.office} office</span>}
            <span className="mt-2 block text-sm text-ink">{r.pending} pending</span>
            {r.pending > 0 && (
              <span className="block text-xs text-ink">oldest {oldest(r.oldest_pending_days)}</span>
            )}
          </button>
        ))}
      </div>

      <p className="text-xs text-muted">
        Darker means more pending cases. Select a region to see its states.
      </p>
      {analytics.regions_provisional && (
        <p className="rounded-[var(--radius-control)] bg-review-soft px-3 py-2 text-xs text-ink">
          Provisional mapping: {analytics.regions_note}
        </p>
      )}

      {current && <RegionDetail region={current} />}

      <details>
        <summary className="cursor-pointer text-sm text-link">Show as a table</summary>
        <table className="mt-2 w-full text-left text-sm">
          <caption className="sr-only">Pending cases by region</caption>
          <thead className="border-b text-xs text-muted">
            <tr>
              <th scope="col" className="py-2 font-normal">Region</th>
              <th scope="col" className="py-2 font-normal">Total</th>
              <th scope="col" className="py-2 font-normal">Pending</th>
              <th scope="col" className="py-2 font-normal">Oldest pending</th>
            </tr>
          </thead>
          <tbody className="divide-y">
            {regions.map((r) => (
              <tr key={r.code}>
                <th scope="row" className="py-2 font-medium">{r.name}</th>
                <td className="py-2">{r.total}</td>
                <td className="py-2 text-review">{r.pending}</td>
                <td className="py-2">{oldest(r.oldest_pending_days)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </details>
    </div>
  );
}

function RegionDetail({ region }: { region: RegionStats }) {
  const params = `region=${encodeURIComponent(region.code)}`;
  return (
    <div className="rounded-[var(--radius-control)] border p-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h3 className="text-sm font-bold">{region.name} region</h3>
        <div className="flex gap-4 text-sm">
          <Link className="text-link underline" to={`/applications?${params}`}>
            Open queue
          </Link>
          <Link className="text-link underline" to={`/reports?${params}`}>
            Report
          </Link>
        </div>
      </div>
      {region.states.length === 0 ? (
        <p className="mt-3 text-sm text-muted">No submitted applications in this region yet.</p>
      ) : (
        <table className="mt-3 w-full text-left text-sm">
          <caption className="sr-only">States in the {region.name} region</caption>
          <thead className="border-b text-xs text-muted">
            <tr>
              <th scope="col" className="py-2 font-normal">State</th>
              <th scope="col" className="py-2 font-normal">Pending</th>
              <th scope="col" className="py-2 font-normal">Oldest pending</th>
              <th scope="col" className="py-2 font-normal">Approved</th>
              <th scope="col" className="py-2 font-normal">Rejected</th>
            </tr>
          </thead>
          <tbody className="divide-y">
            {region.states.map((s) => (
              <tr key={s.state}>
                <th scope="row" className="py-2 font-medium">
                  <Link
                    className="text-link underline"
                    to={`/applications?state=${encodeURIComponent(s.state)}`}
                  >
                    {s.state}
                  </Link>
                </th>
                <td className="py-2 text-review">{s.pending}</td>
                <td className="py-2">{oldest(s.oldest_pending_days)}</td>
                <td className="py-2 text-pass">{s.approved}</td>
                <td className="py-2 text-fail">{s.rejected}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}
