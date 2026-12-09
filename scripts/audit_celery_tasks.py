#!/usr/bin/env python3
"""Print the Celery task audit (limits, retry policy, ack mode) as a markdown table.

    PYTHONPATH=. python scripts/audit_celery_tasks.py

tests/test_celery_task_audit.py enforces the invariants; this script only renders the rows."""
from __future__ import annotations

from workers.celery_app import celery_app


def rows() -> list[dict]:
    import workers.scheduler  # noqa: F401  (registers the beat tasks)

    out = []
    for name, t in sorted(celery_app.tasks.items()):
        if name.startswith("celery."):
            continue
        out.append({"name": name, "soft": t.soft_time_limit, "hard": t.time_limit, "acks_late": bool(t.acks_late),
                    "reject_lost": bool(t.reject_on_worker_lost), "max_retries": t.max_retries})
    return out


def main() -> None:
    print("| Task | soft (s) | hard (s) | acks_late | requeue on kill | max_retries |\n|---|---|---|---|---|---|")
    for r in rows():
        print(f"| `{r['name'].replace('workers.tasks.', '')}` | {r['soft']} | {r['hard']} | {'yes' if r['acks_late'] else 'no'} "
              f"| {'yes' if r['reject_lost'] else 'no'} | {'unlimited' if r['max_retries'] is None else r['max_retries']} |")


if __name__ == "__main__":
    main()
