"""Import one archived GitHub Actions run attempt into a declared workflow."""

from __future__ import annotations

from datetime import datetime
import re

from .core import Job, Workflow


_TIMESTAMP = re.compile(
    r"(?P<clock>[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2})"
    r"(?:\.(?P<fraction>[0-9]{1,6}))?"
    r"(?P<zone>Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])"
)


def import_actions(workflow: object, jobs_payload: object) -> Workflow:
    """Join explicit dependencies to timings using exact REST job names.

    Pass all pages from the same attempt's jobs endpoint, which may omit the
    attempt number in the response. Job durations use the archived start and
    completion timestamps and exclude the time spent waiting for a runner.
    """
    declared = _plan_jobs(workflow)
    durations = _archive_durations(_archive_rows(jobs_payload))
    unexpected = sorted(durations.keys() - declared.keys())
    missing = sorted(declared.keys() - durations.keys())
    if unexpected or missing:
        raise ValueError(f"job names did not match exactly (unexpected {unexpected}, missing {missing})")
    jobs = tuple(
        Job(job_id, durations[name], needs, target)
        for name, (job_id, needs, target) in declared.items()
    )
    return Workflow(jobs)


def _plan_jobs(workflow: object) -> dict[str, tuple[str, tuple[str, ...], bool]]:
    if not isinstance(workflow, dict) or set(workflow) != {"jobs"}:
        raise ValueError("the plan must be an object with a jobs field")
    jobs = workflow["jobs"]
    if not isinstance(jobs, list) or not jobs:
        raise ValueError("plan jobs must be a nonempty array")

    declared = {}
    for index, job in enumerate(jobs, start=1):
        if not isinstance(job, dict):
            raise ValueError(f"plan job {index} must be an object")
        if set(job) - {"id", "name", "needs", "target"}:
            raise ValueError(f"plan job {index} has unknown fields")
        job_id = job.get("id")
        name = job.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"plan job {index} needs a nonempty name")
        if name in declared:
            raise ValueError(f"duplicate plan job name {name!r}")

        needs = job.get("needs", [])
        if not isinstance(needs, list):
            raise ValueError(f"plan job {job_id!r} needs must be an array of job ids")
        declared[name] = (job_id, tuple(needs), job.get("target", False))
    return declared


def _archive_rows(payload: object) -> list[object]:
    pages = payload if isinstance(payload, list) else [payload]
    if not pages:
        raise ValueError("the archive must contain at least one jobs page")
    counts = set()
    rows = []
    for page in pages:
        if not isinstance(page, dict) or not isinstance(page.get("jobs"), list):
            raise ValueError("each jobs page must contain a jobs array and total_count")
        total_count = page.get("total_count")
        if type(total_count) is not int or total_count < 0:
            raise ValueError("jobs page total_count must be a nonnegative integer")
        counts.add(total_count)
        rows.extend(page["jobs"])
    if len(counts) != 1:
        raise ValueError("jobs pages disagree on total_count")
    expected = counts.pop()
    if len(rows) != expected:
        raise ValueError(f"incomplete or overlapping jobs pages (collected {len(rows)} of {expected})")
    return rows


def _archive_durations(rows: list[object]) -> dict[str, int]:
    durations = {}
    job_ids = set()
    run_ids = set()
    attempts = set()
    for job in rows:
        if not isinstance(job, dict):
            raise ValueError("each archived job must be an object")
        job_id = job.get("id")
        run_id = job.get("run_id")
        name = job.get("name")
        if type(job_id) is not int or job_id <= 0:
            raise ValueError("archived job id must be a positive integer")
        if type(run_id) is not int or run_id <= 0:
            raise ValueError("archived run id must be a positive integer")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("archived jobs need a nonempty name")
        if job_id in job_ids:
            raise ValueError(f"duplicate archived job id {job_id}")
        if name in durations:
            raise ValueError(f"duplicate archived job name {name!r}")

        attempt = job.get("run_attempt")
        if "run_attempt" in job and (type(attempt) is not int or attempt <= 0):
            raise ValueError("archived run attempt must be a positive integer when provided")
        job_ids.add(job_id)
        run_ids.add(run_id)
        attempts.add(attempt)
        durations[name] = _duration_ms(job, name)

    if len(run_ids) > 1:
        raise ValueError("archived job rows must share one run id")
    if len(attempts) > 1:
        raise ValueError("archived job rows disagree on run attempt metadata")
    return durations


def _duration_ms(job: dict, name: str) -> int:
    if job.get("status") != "completed" or job.get("conclusion") != "success":
        raise ValueError(f"archived job {name!r} must have completed successfully")
    start = _parse_timestamp(job.get("started_at"), "started_at", name)
    end = _parse_timestamp(job.get("completed_at"), "completed_at", name)
    elapsed = end - start
    if elapsed.days < 0:
        raise ValueError(f"archived job {name!r} completed before it started")
    if elapsed.microseconds % 1000:
        raise ValueError(f"archived job {name!r} duration must be in whole milliseconds")
    seconds = elapsed.days * 86400 + elapsed.seconds
    return seconds * 1000 + elapsed.microseconds // 1000


def _parse_timestamp(value: object, field: str, name: str) -> datetime:
    match = _TIMESTAMP.fullmatch(value) if isinstance(value, str) else None
    message = f"archived job {name!r} needs a valid {field} timestamp with a timezone"
    if match is None:
        raise ValueError(message)

    # Python 3.9's fromisoformat requires exactly three or six fraction digits
    # and an explicit UTC offset in place of the Z suffix.
    fraction = (match["fraction"] or "").ljust(6, "0")
    zone = "+00:00" if match["zone"] == "Z" else match["zone"]
    try:
        return datetime.fromisoformat(f'{match["clock"]}.{fraction}{zone}')
    except ValueError as exc:
        raise ValueError(message) from exc
