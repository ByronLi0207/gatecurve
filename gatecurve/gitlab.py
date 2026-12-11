"""Convert saved GitLab jobs into a stage-ordered workflow."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from itertools import count
from pathlib import Path
import re
from typing import Optional

from .actions import _parse_timestamp
from .core import Job, Workflow, _JOB_ID
from .csv_input import _check_encoding, _export_rows, _rows
from .formats import read_json


_ALIASES = {
    "name": ("job", "job_name", "job name"),
    "stage": (),
    "started_at": ("started_at_utc", "started at"),
    "finished_at": ("finished_at_utc", "finished at", "completed_at", "completed_at_utc"),
    "created_at": ("created_at_utc", "created at"),
}


@dataclass(frozen=True)
class _Timing:
    name: str
    started: datetime
    finished: datetime
    created: Optional[datetime]


def _columns(available):
    selected = {}
    for field, aliases in _ALIASES.items():
        matches = [field] if field in available else [alias for alias in aliases if alias in available]
        if len(matches) > 1:
            raise ValueError(f"ambiguous GitLab fields for {field!r}: {', '.join(matches)}")
        if matches:
            selected[field] = available[matches[0]]
        elif field != "created_at":
            raise ValueError(f"missing required GitLab field {field!r}")
    return selected


def _read_csv(path):
    with path.open(encoding="utf-8-sig", errors="surrogateescape", newline="") as stream:
        rows = _rows(stream, path)
        line, headers = next(rows, (1, []))
        _check_encoding(path, line, headers)
        available = {header.casefold(): header for header in headers}
        selected = _columns(available)
        for header in selected.values():
            if sum(value.casefold() == header.casefold() for value in headers) > 1:
                raise ValueError(f"line {line}: duplicate GitLab header {header!r}")
        return [row for _, row in _export_rows(path, rows, headers)], selected


def _job_ids(names):
    ids = {name: name for name in names if _JOB_ID.fullmatch(name)}
    used = set(ids)
    serials = count(1)
    for name in sorted(names - ids.keys()):
        job_id = re.sub(r"[^A-Za-z0-9_.:-]", "", name).lstrip("_.:-")[:80]
        if not job_id or job_id in used:
            job_id = f"gitlab-job-{next(serials)}"
            while job_id in used:
                job_id = f"gitlab-job-{next(serials)}"
        ids[name] = job_id
        used.add(job_id)
    return ids


def read_gitlab_jobs(path: Path, targets: list[str]) -> tuple[Workflow, list[str], list[str]]:
    """Read one complete Jobs API array or a timestamp CSV with the same fields."""
    try:
        return _read_jobs(path, targets)
    except ValueError as exc:
        raise ValueError(f"GitLab export {path}: {exc}") from exc


def _read_jobs(path, targets):
    rows, csv_columns = _read_csv(path) if path.suffix.casefold() == ".csv" else (read_json(path), None)
    if not isinstance(rows, list) or not rows:
        raise ValueError("expected a nonempty Jobs API array or timing CSV")

    groups = defaultdict(list)
    names = set()
    pipeline_ids = set()
    fields_used = {field: set() for field in _ALIASES}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("each GitLab job must be an object")
        columns = csv_columns if csv_columns is not None else _columns({key: key for key in row})
        name, stage = row[columns["name"]], row[columns["stage"]]
        if not all(isinstance(value, str) and value.strip() for value in (name, stage)):
            raise ValueError("each GitLab job needs a nonempty name and stage")

        pipeline = row.get("pipeline")
        if isinstance(pipeline, dict) and "id" in pipeline:
            pipeline_id = pipeline["id"]
            if type(pipeline_id) is not int or pipeline_id <= 0:
                raise ValueError(f"job {name!r} has an invalid pipeline ID")
            pipeline_ids.add(pipeline_id)

        start, finish = row[columns["started_at"]], row[columns["finished_at"]]
        if not start and not finish and row.get("status") in ("manual", "skipped"):
            continue
        origin = row.get(columns.get("created_at"))
        created = _parse_timestamp(origin, columns["created_at"], name) if origin not in (None, "") else None
        started = _parse_timestamp(start, columns["started_at"], name)
        finished = _parse_timestamp(finish, columns["finished_at"], name)
        if finished < started or (created is not None and started < created):
            raise ValueError(f"job {name!r} timestamps must run from creation to start to finish")
        if name in names:
            raise ValueError(f"duplicate GitLab job name {name!r}. Export a single pipeline without retried jobs.")
        names.add(name)
        groups[stage].append(_Timing(name, started, finished, created))
        for field, column in columns.items():
            if field != "created_at" or created is not None:
                fields_used[field].add(column)

    if len(pipeline_ids) > 1:
        raise ValueError("all GitLab jobs must belong to one pipeline")
    if not groups:
        raise ValueError("no GitLab jobs have start and finish times")
    unknown = set(targets) - names
    if unknown:
        raise ValueError(f"unknown --target job names {sorted(unknown)}. Use exact names from the export.")

    jobs, stages = _stage_workflow(groups, _job_ids(names), set(targets))
    return Workflow(tuple(jobs)), stages, [column for fields in fields_used.values() for column in sorted(fields)]


def _stage_workflow(groups, ids, targets):
    first = {stage: min(job.started for job in jobs) for stage, jobs in groups.items()}
    last = {stage: max(job.finished for job in jobs) for stage, jobs in groups.items()}
    stages = sorted(groups, key=lambda stage: (first[stage], last[stage], stage))
    origin = min(job.created or job.started for jobs in groups.values() for job in jobs)

    def milliseconds(instant):
        return (instant - origin + timedelta(microseconds=500)) // timedelta(milliseconds=1)

    previous = None
    ready = origin
    needs = ()
    jobs = []
    for stage in stages:
        if first[stage] < ready:
            raise ValueError(
                f"GitLab stages {previous!r} and {stage!r} overlap. "
                "Use an explicit workflow for pipelines with cross-stage needs."
            )
        for job in groups[stage]:
            start = milliseconds(job.started)
            jobs.append(Job(ids[job.name], milliseconds(job.finished) - start, needs, job.name in targets,
                            queue_ms=start - milliseconds(ready)))
        needs = tuple(ids[job.name] for job in groups[stage])
        previous = stage
        ready = last[stage]
    return jobs, stages
