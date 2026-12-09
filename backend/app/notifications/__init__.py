"""Notifications: an in-app message per person plus an outbox for email.

    producers.py   what gets said, when (alerts, assignments, stage changes, decisions ...)
    core.py        notify() and resolve_recipients(): write in the caller's transaction, dedupe
    channels.py    the dev mailbox (default) and SMTP (only when WASP_SMTP_HOST is set)
    delivery.py    deliver_pending(): backoff, dead rows, FOR UPDATE SKIP LOCKED
    tasks.py       the Celery task beat runs, and the enqueue after a commit

Nothing here changes a case: a notification only tells someone something already recorded.
"""

from app.notifications.core import notify, resolve_recipients

__all__ = ["notify", "resolve_recipients"]
