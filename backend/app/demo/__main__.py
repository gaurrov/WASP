"""Demo tooling. Run inside the backend container:

  python -m app.demo prefetch              # before going offline: documents + embedding model
  python -m app.demo preflight             # is everything the demo needs up?
  python -m app.demo reset                 # wipe applications (dev only)
  python -m app.demo load --stage STAGE    # jump to a point in the story (resets first)
  python -m app.demo load --story committee --stage visit_booked   # the expert-visit story
  python -m app.demo rehearse --times 5    # run the whole story N times, asserting each step
  python -m app.demo metrics               # measured pitch numbers (writes /data/METRICS.md)
  python -m app.demo digest                # send today's alert digest now (dev only)
  python -m app.demo tamper [--application ID] [--undo]   # edit a case's audit chain (dev only)

Stages: draft, submitted, clarification, resubmitted, approved, renewed.
Committee story stages: intake, scrutiny, claimed, visit_booked, milestones, advanced, approved,
public. `rehearse` runs the main story, then the committee story.
"""

import argparse
import json
import sys
import time
import traceback
import uuid
from pathlib import Path

from app.demo import committee, ops, scenario
from app.demo.client import DemoError
from app.notifications.tasks import daily_digest_task


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.demo",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("prefetch")
    sub.add_parser("preflight")
    sub.add_parser("reset")
    sub.add_parser("spread")
    sub.add_parser("digest")
    load_cmd = sub.add_parser("load")
    load_cmd.add_argument("--story", choices=["main", "committee"], default="main")
    load_cmd.add_argument("--stage", choices=[*scenario.STAGES, *committee.STAGES])
    load_cmd.add_argument("--keep", action="store_true", help="don't reset first")
    rehearse_cmd = sub.add_parser("rehearse")
    rehearse_cmd.add_argument("--times", type=int, default=1)
    metrics_cmd = sub.add_parser("metrics")
    metrics_cmd.add_argument("--runs", type=int, default=3)
    tamper_cmd = sub.add_parser("tamper")
    tamper_cmd.add_argument("--application", type=uuid.UUID, default=None)
    tamper_cmd.add_argument("--undo", action="store_true")
    args = parser.parse_args()

    if args.command == "prefetch":
        ops.prefetch()
    elif args.command == "preflight":
        return 0 if ops.preflight() else 1
    elif args.command == "reset":
        ops.reset()
        print("Reset: applications, documents, findings, alerts and workflow state removed.")
    elif args.command == "load":
        ops.require_dev()
        if not args.keep:
            ops.reset()
        if args.story == "committee":
            story = args.stage or "visit_booked"
            if story not in committee.STAGES:
                raise SystemExit(f"committee stages: {', '.join(committee.STAGES)}")
            case = committee.run(until=story)
            print(
                f"Loaded committee stage '{story}': http://127.0.0.1:5173/applications/{case.app_id}"
            )
        else:
            stage = args.stage or "submitted"
            if stage not in scenario.STAGES:
                raise SystemExit(f"main stages: {', '.join(scenario.STAGES)}")
            demo = scenario.run(until=stage)
            print(f"Loaded stage '{stage}': http://127.0.0.1:5173/applications/{demo.app_id}")
    elif args.command == "digest":
        ops.require_dev()
        sent = daily_digest_task()
        print(f"Digest: {sent} sent (repeats today are skipped).")
    elif args.command == "spread":
        ops.require_dev()
        ops.spread()
        print("Spread: one pending case for each of three more institutions.")
    elif args.command == "rehearse":
        return rehearse(args.times)
    elif args.command == "metrics":
        ops.require_dev()
        report = ops.metrics(args.runs)
        Path("/data/METRICS.md").write_text(report)
        print(report)
    elif args.command == "tamper":
        hit = ops.tamper(args.application, undo=args.undo)
        state = "restored" if args.undo else "edited"
        print(f"Event {hit['event_id']} {state} in case {hit['application_id']}.")
        print(json.dumps(hit["verify"], default=str, indent=2))
    return 0


def rehearse(times: int) -> int:
    ops.require_dev()
    runs = []
    for i in range(1, times + 1):
        ops.reset()
        start = time.perf_counter()
        try:
            demo = scenario.run()
            ops.tamper_check(demo.app_id)
        except (DemoError, Exception) as exc:  # noqa: BLE001 — report which run/stage broke
            print(f"Run {i}/{times}: FAILED — {exc}")
            traceback.print_exc()
            return 1
        runs.append(demo)
        steps = " · ".join(f"{k} {v:.1f}s" for k, v in demo.timings.items())
        print(f"Run {i}/{times}: story 1 passed in {time.perf_counter() - start:.1f}s  ({steps})")
        # The second story runs after the first, on the same data.
        second = time.perf_counter()
        try:
            story = committee.run()
        except (DemoError, Exception) as exc:  # noqa: BLE001 — report which run/stage broke
            print(f"Run {i}/{times}: committee story FAILED — {exc}")
            traceback.print_exc()
            return 1
        steps = " · ".join(f"{k} {v:.1f}s" for k, v in story.timings.items())
        print(f"Run {i}/{times}: story 2 passed in {time.perf_counter() - second:.1f}s  ({steps})")
    try:  # other regions for the heatmap; the story itself is unchanged
        ops.spread()
    except (DemoError, Exception) as exc:  # noqa: BLE001 — report it like a failed run
        print(f"Spread FAILED — {exc}")
        traceback.print_exc()
        return 1
    caught, total = sum(runs[-1].detected.values()), len(runs[-1].detected)
    print(f"\n{times}/{times} rehearsals passed (both stories); {caught}/{total} issues caught.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
