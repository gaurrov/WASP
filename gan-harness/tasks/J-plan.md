# Task J plan (ECC planner): alert tiers and a daily digest

No model change, no migration and no new dependency.
- **Tiers** are computed when read: the window runs from `created_at` to `due_at`.
- **Digest dedupe** goes through the existing unique index on `notifications.dedupe_key`.

**Behaviour change (accepted).** Today every `alert_raised` is sent immediately (`scan.py` ~122). A newly raised alert is about 0% into its window, so it is a `notice` and moves into the digest.
- **Tests to update.** Two in `tests/test_notifications.py` (~458-462 committee stage alert at day 6; ~488-491 clarification alert). New assertions are in Step 6.
- **Still immediate, with tests unchanged:**
  - overdue and escalated alerts (`_advance`, `scan.py` ~73-89; tests at `test_notifications.py` ~466-477 and `test_monitoring.py` ~73);
  - reopened alerts;
  - critical-severity alerts.

## Step 1: tier
- **`config.py` (monitoring block).** Add `alert_tier_warning: float = 0.5` and `alert_tier_imminent: float = 0.8`, commented `# provisional, not an APH norm`.
- **`monitoring/obligations.py`, after `Obligation`.** This module has no notifications import, so there is no import cycle.
  - `TIERS = ("notice", "warning", "imminent", "overdue")`.
  - `alert_tier(alert, now) -> str | None`:
    - None if the alert is resolved or has no `due_at`;
    - "overdue" if `now > due_at` or the status is OVERDUE or ESCALATED;
    - otherwise `used = (now - created_at) / (due_at - created_at)` (1 if the window is ≤ 0), compared with the thresholds.
  - Add the comment `shortcut: window starts at created_at, so a reopened alert keeps its first start; store a window start if that matters.`
- **`api/alerts.py`.**
  - Add `tier: str | None` to `AlertOut`.
  - `list_alerts` takes `tier: Literal[*TIERS] | None = None`. Compute `now` once, set `tier` on each row, and filter in Python, since the tier is derived.

## Step 2: what notifies immediately
- **`notifications/producers.py` `alert_event`.** Add an "imminent" entry to the prefix, lead and token dicts:
  - prefix "Due soon: "
  - lead "This is due soon. "
  - token `f":{due}"`, so it fires once per deadline.
- **`monitoring/scan.py`.**
  - Add `_immediate(alert, now)`: True if severity is CRITICAL or the tier is imminent or overdue.
  - When an alert is raised, call `alert_event(... "raised")` only if `_immediate` is true. After flush, use `alert.created_at or now`. The audit `_event(... "raised")` stays unconditional.
  - In `_advance`, before the overdue check: if `due_at` is set, `now <= due_at` and the tier is "imminent", call `alert_event(db, alert, "imminent", now, app)`. It writes no audit event, because no state changes.
  - The escalation logic is unchanged.

## Step 3: daily digest
- **`producers.py`.** Add `IST = timezone(timedelta(hours=5, minutes=30))` (no DST, so no tzdata needed) and `daily_digest(db, now) -> int`:
  - Take the open alerts that have an `application_id`.
  - Find recipients with `resolve_recipients(db, app, alert.audience)` (no escalation) and bucket them per user.
  - For each user with a non-empty bucket, call `notify(db, "alert_digest", [user], title=f"Your open alerts, {day:%d %b %Y}: {n}", body=..., link="/alerts", dedupe_key=f"digest:{day.isoformat()}")`, where `day = now.astimezone(IST).date()`. `notify` appends the user id, which gives a per-user, per-day key.
  - Body: for each tier from overdue down to notice, a heading, then `- {case label}: {title} (due 12 Dec 2026)` sorted by case.
  - A user with no open alerts gets nothing: no notify call and no skipped event.
  - Add the comment `shortcut: recipients resolved per alert (N queries); batch if alert counts grow`.
- **`notifications/tasks.py`.** `@celery_app.task(name="app.notifications.daily_digest")`: open a SessionLocal, call `daily_digest(db, datetime.now(UTC))`, commit, and return the count.
- **`worker.py` beat.** Add `"alerts-digest": {"task": "app.notifications.daily_digest", "schedule": crontab(hour=3, minute=30)}` with the comment `# 09:00 IST (UTC+5:30, no DST)`.

## Step 4: frontend
- **`applications.ts`.** Add `Alert.tier: "notice" | "warning" | "imminent" | "overdue" | null`, and a `tier?` parameter on `fetchAlerts`.
- **`AlertCard.tsx`.**
  - A TIER map: notice neutral "Notice", warning info "Warning", imminent review "Due soon", overdue fail "Overdue". No stamp.
  - Show the pill in the card and row variants only when the tier differs from the status label.
- **`AlertsPage.tsx`.**
  - A second tablist for the tier ("Any", "Notice", "Warning", "Due soon", "Overdue"), with the query key `["alerts", filter, tier]`.
  - A muted paragraph headed "How alerts reach you": "Alerts that are due soon, overdue or critical notify you straight away. Others are collected into one summary each morning at 09:00 IST."
- **`NotificationsPage.tsx`.** The link label is "Open alerts" for `alert_digest`, otherwise "Open the case".

## Step 5: demo and docs
- **`demo/__main__.py`.** A `digest` subcommand: `ops.require_dev()`, call the digest directly, then print "Digest: N sent (repeats today are skipped)." Update the docstring.
- **`docs/DEMO.md`.** In the notifications block, the admin runs `python -m app.demo digest` and the institution opens Notifications. Talking point: "One morning summary instead of a message per alert. Only urgent ones interrupt you."
- **README.** Notifications module: `daily_digest` and the 09:00 IST beat entry. Alerts API: `?tier=`. The tier thresholds are provisional.
- **Demo story.** Check the committee story still passes.

## Step 6: tests (`tests/test_alert_tiers.py`, reusing the helpers in `test_notifications.py`)
1. **Tier boundaries.** On an unsaved `Alert(created_at=t0, due_at=t0+10d)`:

   | Days in | Tier |
   |---|---|
   | 4.9 | notice |
   | 5.0 | warning |
   | 7.9 | warning |
   | 8.0 | imminent |
   | 10.0 | imminent |
   | 10.01 | overdue |

   A missing `due_at` or a resolved alert gives None. ESCALATED gives overdue.
2. **Routing.**
   - A clarification alert gives no `alert_raised`.
   - A scan past 80% gives exactly one `alert_imminent`, and a repeat scan does not add another.
   - A critical alert (an expired certificate) still notifies immediately.
3. **Digest content and dedupe.**
   - The institution gets one `alert_digest` with `link == "/alerts"`, whose body contains the tier heading, the title and the case label.
   - A second run on the same day adds nothing.
   - The reviewer gets nothing for alerts addressed to the institution.
4. **Timezone.**
   - Runs at 18:29Z and 18:31Z on 2026-12-10 fall on different IST days, so 2 digests.
   - Runs at 03:00Z and 17:00Z fall on the same IST day, so 1 digest.
   - The beat entry has hour {3} and minute {30}.
5. **Empty digest.** No open alerts: nothing is sent and no `notification_skipped` is written.
6. **Escalations unaffected.** The existing escalation tests pass unchanged.
7. **Updated tests in `test_notifications.py`.**
   - ~458-462: the committee gets no `alert_raised`, and one digest lists the alert. Repeat scans add nothing.
   - ~488-491: no immediate `alert_raised`, the digest contains the title and links to `/alerts`, and nothing goes to the reviewer.

**Order.** 1 and 2 with their tests → 3 → 6 → 4 (`npm run build`) → 5. Then `docker compose restart worker beat`.

**Out of scope.** A per-user digest opt-out, which would need a users column and a migration.
