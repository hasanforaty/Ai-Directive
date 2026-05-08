"""Cron scheduling for workflows (APScheduler).

A workflow with a cron `schedule` (e.g. "0 8 * * *" for 8am daily) runs
automatically. reschedule() is called whenever a workflow is created, edited,
or deleted so its job stays in sync.
"""

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from . import db, workflow

_sched: AsyncIOScheduler | None = None


async def _run_job(wid: int) -> None:
    wf = db.get_workflow(wid)
    if not wf:
        return
    run_id = db.start_run(wid)
    status, log = await workflow.run_workflow(wf, allow_trusted_mutating_tools=True)
    error = next((e["error"] for e in log if e.get("error")), None)
    db.finish_run(run_id, status, log, error)


def start() -> None:
    """Start the scheduler and register every workflow that has a schedule."""
    global _sched
    if _sched is not None:
        return
    # Jobs are rebuilt from the workflows table on every start (below), so no
    # persistent jobstore is needed. These defaults make firing robust:
    #   coalesce          — collapse multiple missed runs (app was down) into one
    #   max_instances=1   — a long workflow won't double-fire if the next tick
    #                       arrives before it finishes
    #   misfire_grace_time— still run a run that was due in the last hour
    _sched = AsyncIOScheduler(job_defaults={
        "coalesce": True,
        "max_instances": 1,
        "misfire_grace_time": 3600,
    })
    _sched.start()
    for wf in db.list_workflows():
        reschedule(wf["id"])


def reschedule(wid: int) -> None:
    """Sync a single workflow's job with its current schedule."""
    if _sched is None:
        return
    job_id = f"wf-{wid}"
    if _sched.get_job(job_id):
        _sched.remove_job(job_id)
    wf = db.get_workflow(wid)
    if wf and wf.get("schedule"):
        try:
            _sched.add_job(
                _run_job, CronTrigger.from_crontab(wf["schedule"]),
                args=[wid], id=job_id, replace_existing=True,
            )
        except Exception:
            pass  # invalid cron string — leave it manual-only
