# WASP — measured metrics

Measured 2026-12-10 13:00 UTC with `docker compose exec backend python -m app.demo metrics --runs 1`,
on the local Docker stack (`docker-compose.yml`, not the offline override), on the synthetic ABC
Institute set. These are one-run figures. Earlier runs, with three runs, are not kept here.

Synthetic documents are cleaner than real ones: re-measure on real samples before quoting these as
production figures. Nothing here has been measured on real institution documents.

## Document intelligence

| Metric | Value |
|---|---|
| Documents (incl. 3 scans) | 43 |
| Document type classification | 100% |
| Fields extracted correctly | 99.4% (169/170) |
| Wrong but flagged for human review | 0.6% |
| **Silently wrong** | **0.0%** |
| Missing | 0.0% |

## Planted issues caught

| Issue | Caught |
|---|---|
| Poor scan flagged for verification | yes |
| Missing building certificate | yes |
| 3 faculty without certificates | yes |
| Name mismatch (S. Priya / S. Priyaa) | yes |
| Faculty shortfall vs 1:20 (provisional rule) | yes |
| Fire NOC expiring in 30 days | yes |

## End-to-end timings (one run, real worker)

| Step | Time |
|---|---|
| Upload 41 documents + extraction (incl. OCR) | 4.3 s |
| Submission → findings ready for review | 0.8 s |
| Clarification request | 0.6 s |
| Fix 2 documents + resubmit → re-evaluated | 1.3 s |
| Overrides + approval | 1.5 s |
| Time-travel scan + renewal → alert auto-resolved | 0.6 s |

The six steps add up to about 9 seconds. The timings are a single run, so they are not a
distribution.

Re-validation after resubmission re-checked **3 of 8** rules; the other 5 findings were carried over
unchanged. The count rose from 3 of 7 when LAND-LEASE-001 was added. The figure was measured on the
case's current findings, and it is checked by the `rehearse` assertion that the re-checked rules are
exactly DOC-REQ-001, DOC-TYPE-001 and FAC-QUAL-001.

Not measured: time saved versus manual scrutiny (needs a pilot with real reviewers).
