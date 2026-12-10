"""Import one archived GitHub Actions run attempt into a declared workflow."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from fractions import Fraction
import re
from typing import Optional

from .core import Job, Workflow


_TIMESTAMP = re.compile(
    r"(?P<clock>[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2})"
    r"(?:\.(?P<fraction>[0-9]{1,6}))?"
    r"(?P<zone>Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])"
)


@dataclass(frozen=True)
class _ArchivedJob:
    id: int
    start: datetime
    finish: datetime
    duration_ms: int


@dataclass(frozen=True)
class _Archive:
    jobs: dict[str, _ArchivedJob]
    run_id: int
    run_attempt: Optional[int]


def import_actions(workflow: object, jobs_payload: object) -> Workflow:
    """Join explicit dependencies to timings using exact REST job names.

    Pass all pages from the same attempt's jobs endpoint, which may omit the
    attempt number in the response. The manifest's run and attempt IDs are
    checked against the fields present in each row. For a row without an
    attempt number, the manifest's value is supplied by the caller. Job
    durations use the archived start and completion timestamps.
    """
    imported, _ = import_actions_with_provenance(workflow, jobs_payload)
    return imported


def draft_plan(jobs_payload: object) -> dict:
    """Draft an unreviewed plan in numeric job ID order."""
    archive = _read_archive(jobs_payload)
    ordered = sorted(archive.jobs.items(), key=lambda pair: pair[1].id)
    return {
        "schema_version": 1,
        "reviewed": False,
        "jobs": [
            {"id": f"job-{job.id}", "name": name, "needs": [], "target": False}
            for name, job in ordered
        ],
    }


def import_actions_with_provenance(workflow: object, jobs_payload: object) -> tuple[Workflow, dict]:
    """Import the workflow with original display labels and archived timing.

    The span from earliest start to latest finish is an integer in milliseconds
    when possible and an exact rational string otherwise.
    """
    declared = _plan_jobs(workflow)
    archive = _read_archive(jobs_payload)
    timings = archive.jobs
    unexpected = sorted(timings.keys() - declared.keys())
    missing = sorted(declared.keys() - timings.keys())
    if unexpected or missing:
        raise ValueError(f"job names did not match exactly (unexpected {unexpected}, missing {missing})")
    imported = Workflow(tuple(
        Job(job_id, timings[name].duration_ms, needs, target)
        for name, (job_id, needs, target) in declared.items()
    ))
    by_id = {job_id: timings[name] for name, (job_id, _, _) in declared.items()}
    for job in imported.jobs:
        for need in job.needs:
            if by_id[job.id].start < by_id[need].finish:
                raise ValueError(
                    f"job {job.id!r} started before its declared prerequisite {need!r} finished"
                )

    first_start = min(job.start for job in timings.values())
    last_finish = max(job.finish for job in timings.values())
    microseconds = (last_finish - first_start) // timedelta(microseconds=1)
    span_ms = Fraction(microseconds, 1000)
    labels = {job_id: name for name, (job_id, _, _) in declared.items()}
    return imported, {
        "run_id": archive.run_id,
        "run_attempt": archive.run_attempt,
        "observed_span_ms": span_ms.numerator if span_ms.denominator == 1 else str(span_ms),
        "job_labels": dict(sorted(labels.items())),
    }


def _plan_jobs(workflow: object) -> dict[str, tuple[str, tuple[str, ...], bool]]:
    if not isinstance(workflow, dict) or set(workflow) - {"schema_version", "jobs", "reviewed"} or "jobs" not in workflow:
        raise ValueError("the plan must contain schema_version, reviewed and jobs")
    if type(workflow.get("schema_version")) is not int or workflow["schema_version"] != 1:
        raise ValueError("the Actions plan requires schema_version 1")
    if workflow.get("reviewed") is not True:
        raise ValueError("review the plan dependencies and targets, then set reviewed to true")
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


def _capture_pages(payload: object) -> tuple[list[object], Optional[int], Optional[int]]:
    if isinstance(payload, dict) and "pages" in payload:
        if set(payload) != {"run_id", "run_attempt", "pages"}:
            raise ValueError("capture manifest requires run_id, run_attempt and pages")
        run_id = payload["run_id"]
        run_attempt = payload["run_attempt"]
        pages = payload["pages"]
        if type(run_id) is not int or run_id <= 0:
            raise ValueError("manifest run id must be a positive integer")
        if type(run_attempt) is not int or run_attempt <= 0:
            raise ValueError("manifest run attempt must be a positive integer")
        if not isinstance(pages, list):
            raise ValueError("manifest pages must be an array")
        return pages, run_id, run_attempt
    return (payload if isinstance(payload, list) else [payload]), None, None


def _archive_rows(pages: list[object]) -> list[object]:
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


def _read_archive(payload: object) -> _Archive:
    pages, manifest_run_id, manifest_attempt = _capture_pages(payload)
    timings = {}
    job_ids = set()
    run_ids = set()
    attempts = set()
    for job in _archive_rows(pages):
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
        if name in timings:
            raise ValueError(f"duplicate archived job name {name!r}")

        attempt = job.get("run_attempt")
        if "run_attempt" in job and (type(attempt) is not int or attempt <= 0):
            raise ValueError("archived run attempt must be a positive integer when provided")
        job_ids.add(job_id)
        run_ids.add(run_id)
        attempts.add(attempt)
        timings[name] = _job_timing(job, name, job_id)

    if not timings:
        raise ValueError("the archive must contain at least one archived job")
    if manifest_run_id is not None and run_ids - {manifest_run_id}:
        raise ValueError("archived job rows disagree with the manifest run id")
    if len(run_ids) > 1:
        raise ValueError("archived job rows must share one run id")
    if manifest_attempt is not None:
        if attempts - {manifest_attempt, None}:
            raise ValueError("archived job rows disagree with the manifest run attempt")
    elif len(attempts) > 1:
        raise ValueError("archived job rows disagree on run attempt metadata")
    attempt = manifest_attempt if manifest_attempt is not None else attempts.pop()
    return _Archive(timings, run_ids.pop(), attempt)


def _job_timing(job: dict, name: str, job_id: int) -> _ArchivedJob:
    status, conclusion = job.get("status"), job.get("conclusion")
    if status != "completed" or conclusion != "success":
        raise ValueError(
            f"archived job {name!r} has status {status!r} and conclusion {conclusion!r}. "
            "Choose an attempt where every job completed successfully."
        )
    start = _parse_timestamp(job.get("started_at"), "started_at", name)
    end = _parse_timestamp(job.get("completed_at"), "completed_at", name)
    elapsed = end - start
    if elapsed.days < 0:
        raise ValueError(f"archived job {name!r} completed before it started")
    if elapsed.microseconds % 1000:
        raise ValueError(f"archived job {name!r} duration must be in whole milliseconds")
    seconds = elapsed.days * 86400 + elapsed.seconds
    return _ArchivedJob(job_id, start, end, seconds * 1000 + elapsed.microseconds // 1000)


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
