"""Convert saved GitLab jobs into a stage-ordered workflow."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from itertools import count
import json
from pathlib import Path
import re
from typing import Optional

from .actions import _parse_timestamp
from .core import Job, Workflow, _JOB_ID, _MAX_DURATION_MS
from .csv_input import _check_encoding, _export_rows, _rows
from .formats import parse_json


_ALIASES = {
    "name": ("job", "job_name", "job name"),
    "stage": (),
    "started_at": ("started_at_utc", "started at"),
    "finished_at": ("finished_at_utc", "finished at", "completed_at", "completed_at_utc"),
    "created_at": ("created_at_utc", "created at"),
    "status": (),
    "pipeline_id": (),
}
_CSV_ALIASES = {**_ALIASES, "status": ("job status", "job_status"), "pipeline_id": ("pipeline id",)}
_OPTIONAL_FIELDS = {"created_at", "status", "pipeline_id"}
_UNREPORTED_FIELDS = {"status", "pipeline_id"}
_JSON_WHITESPACE = re.compile(r"[ \t\r\n]*")


@dataclass(frozen=True)
class _Location:
    path: Path
    record: int
    json_source: Optional[str] = None

    def __str__(self):
        if self.json_source is None:
            return f"{self.path}: line {self.record}"
        source = self.json_source
        decoder = json.JSONDecoder()
        # Resolve physical lines only on errors, from the JSON already validated.
        index = _JSON_WHITESPACE.match(source).end() + 1
        for _ in range(self.record - 1):
            _, end = decoder.raw_decode(source, _JSON_WHITESPACE.match(source, index).end())
            index = _JSON_WHITESPACE.match(source, end).end() + 1
        start = _JSON_WHITESPACE.match(source, index).end()
        line = source.count("\n", 0, start) + 1
        return f"{self.path}: line {line}, job {self.record}"


@dataclass(frozen=True)
class _Timing:
    name: str
    started: datetime
    finished: datetime
    created: Optional[datetime]
    location: _Location
    columns: dict[str, str]


def _input_error(location, column, message):
    return ValueError(f"{location}, column {column!r}: {message}")


def _columns(fields, location, *, fold_headers=False):
    available = defaultdict(list)
    for index, field in enumerate(fields, 1):
        available[field.casefold() if fold_headers else field].append((index, field))
    selected = {}
    field_aliases = _CSV_ALIASES if fold_headers else _ALIASES
    for field, aliases in field_aliases.items():
        matches = [field] if field in available else [alias for alias in aliases if alias in available]
        if len(matches) > 1:
            original = sorted(available[match][0] for match in matches)
            names = ", ".join(repr(name) for _, name in original)
            raise _input_error(
                location, original[1][1],
                f"ambiguous GitLab fields for {field!r}. Rename the intended header to {field!r} "
                f"or keep only one of {names}.",
            )
        if matches:
            entries = available[matches[0]]
            if len(entries) > 1:
                index, duplicate = entries[1]
                raise _input_error(
                    location, duplicate, f"Remove or rename the duplicate header at column {index}."
                )
            selected[field] = entries[0][1]
        elif field not in _OPTIONAL_FIELDS:
            raise _input_error(location, field, f"missing required GitLab field. Add {field!r} to the export.")
    return selected


def _read_csv(path):
    with path.open(encoding="utf-8-sig", errors="surrogateescape", newline="") as stream:
        rows = _rows(stream, path)
        line, headers = next(rows, (1, []))
        _check_encoding(path, line, headers)
        header = _Location(path, line)
        selected = _columns(headers, header, fold_headers=True)
        return [(_Location(path, line), row) for line, row in _export_rows(path, rows, headers)], selected, header


def _read_json(path):
    try:
        source = path.read_text(encoding="utf-8-sig")
        rows = parse_json(source)
    except UnicodeDecodeError as exc:
        line = exc.object.count(b"\n", 0, exc.start) + 1
        column = exc.start - exc.object.rfind(b"\n", 0, exc.start)
        raise _input_error(_Location(path, line), column, "invalid UTF-8. Save the file as UTF-8 JSON.") from exc
    except ValueError as exc:
        raise ValueError(f"GitLab export {path}: {exc}") from exc
    if not isinstance(rows, list):
        raise _input_error(_Location(path, 1), 1, "expected a Jobs API array. Export the list of jobs as JSON.")
    return ((_Location(path, index, source), row) for index, row in enumerate(rows, 1))


def _timestamp(value, location, column, name):
    if value is None or value == "":
        raise _input_error(location, column, f"job {name!r} has no timestamp. "
                           "Re-export after jobs have finished or remove rows for jobs that never ran.")
    try:
        return _parse_timestamp(value, column, name)
    except ValueError as exc:
        raise _input_error(location, column, f"invalid timestamp {value!r}. "
                           "Enter an ISO 8601 timestamp with a timezone, such as 2026-01-01T09:00:00Z.") from exc


def _pipeline_id(row, columns, location):
    pipeline = row.get("pipeline")
    flat_column = columns.get("pipeline_id")
    if isinstance(pipeline, dict) and "id" in pipeline:
        column = "pipeline.id"
        pipeline_id = pipeline["id"]
        if type(pipeline_id) is int and pipeline_id > 0:
            return column, str(pipeline_id)
    elif flat_column in row and row[flat_column] not in (None, ""):
        column = flat_column
        pipeline_id = row[column]
        if type(pipeline_id) is int and pipeline_id > 0:
            return column, str(pipeline_id)
        if isinstance(pipeline_id, str):
            pipeline_id = pipeline_id.lstrip("0")
            if pipeline_id.isascii() and pipeline_id.isdecimal():
                return column, pipeline_id
    else:
        return None, None
    raise _input_error(location, column, "invalid pipeline ID. Enter a positive integer from the export.")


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
    if path.suffix.casefold() == ".csv":
        rows, csv_columns, header = _read_csv(path)
    else:
        rows, csv_columns, header = _read_json(path), None, _Location(path, 1)

    groups = defaultdict(list)
    names = {}
    first_pipeline_id = None
    fields_used = {field: set() for field in _ALIASES if field not in _UNREPORTED_FIELDS}
    for location, row in rows:
        if not isinstance(row, dict):
            raise _input_error(location, "name", "expected a jobs object. Export each job as a JSON object.")
        columns = csv_columns if csv_columns is not None else _columns(row, location)
        name, stage = row[columns["name"]], row[columns["stage"]]
        for field, value in (("name", name), ("stage", stage)):
            if not isinstance(value, str) or not value.strip():
                raise _input_error(location, columns[field], f"Enter a nonempty job {field}.")

        pipeline_column, pipeline_id = _pipeline_id(row, columns, location)
        if pipeline_id is not None:
            if first_pipeline_id is not None and first_pipeline_id != pipeline_id:
                raise _input_error(location, pipeline_column, f"pipeline {pipeline_id} differs from "
                                   f"pipeline {first_pipeline_id}. Export jobs from only one pipeline.")
            first_pipeline_id = pipeline_id

        start, finish = row[columns["started_at"]], row[columns["finished_at"]]
        if start in (None, "") and finish in (None, "") and row.get(columns.get("status")) in ("manual", "skipped"):
            continue
        origin = row.get(columns.get("created_at"))
        created = _timestamp(origin, location, columns["created_at"], name) if origin not in (None, "") else None
        started = _timestamp(start, location, columns["started_at"], name)
        finished = _timestamp(finish, location, columns["finished_at"], name)
        if finished < started:
            raise _input_error(location, columns["finished_at"], "finish precedes start. Correct the timestamps.")
        if created is not None and started < created:
            raise _input_error(location, columns["created_at"], "creation follows start. Correct the timestamps.")
        if name in names:
            raise _input_error(location, columns["name"],
                               f"duplicate GitLab job name {name!r} (first at {names[name]}). "
                               "Export a single pipeline without retried jobs.")
        names[name] = location
        groups[stage].append(_Timing(name, started, finished, created, location, columns))
        for field, used_columns in fields_used.items():
            if field in columns and (field != "created_at" or created is not None):
                used_columns.add(columns[field])

    if not groups:
        raise _input_error(header, "started_at", "no GitLab jobs have start and finish times. Export completed jobs.")
    unknown = set(targets) - names.keys()
    if unknown:
        raise ValueError(f"GitLab export {path}: unknown --target job names {sorted(unknown)}. "
                         "Use exact names from the export.")

    jobs, stages = _stage_workflow(groups, _job_ids(set(names)), set(targets))
    return Workflow(tuple(jobs)), stages, [column for fields in fields_used.values() for column in sorted(fields)]


def _stage_workflow(groups, ids, targets):
    first = {stage: min(jobs, key=lambda job: job.started) for stage, jobs in groups.items()}
    last = {stage: max(job.finished for job in jobs) for stage, jobs in groups.items()}
    stages = sorted(groups, key=lambda stage: (first[stage].started, last[stage], stage))
    origin_job = min((job for jobs in groups.values() for job in jobs), key=lambda job: job.created or job.started)
    origin = origin_job.created or origin_job.started

    def milliseconds(elapsed):
        return (elapsed + timedelta(microseconds=500)) // timedelta(milliseconds=1)

    previous = None
    ready = origin
    needs = ()
    jobs = []
    for stage in stages:
        first_job = first[stage]
        if first_job.started < ready:
            raise _input_error(
                first_job.location, first_job.columns["started_at"],
                f"GitLab stages {previous!r} and {stage!r} overlap. "
                "Use an explicit workflow for pipelines with cross-stage needs.",
            )
        for job in groups[stage]:
            span = milliseconds(job.finished - origin) - milliseconds(ready - origin)
            # Keep each rounded finish while assigning the nearest feasible runtime.
            runtime = span if job.started == ready else min(span, milliseconds(job.finished - job.started))
            queue = span - runtime
            if runtime > _MAX_DURATION_MS:
                raise _input_error(job.location, job.columns["finished_at"],
                                   "runtime exceeds 1,000,000,000 seconds. Check the start and finish timestamps.")
            if queue > _MAX_DURATION_MS:
                if previous is None and origin_job.created is not None:
                    raise _input_error(origin_job.location, origin_job.columns["created_at"],
                                       "wait exceeds 1,000,000,000 seconds. Check the creation and start timestamps.")
                raise _input_error(job.location, job.columns["started_at"],
                                   "wait exceeds 1,000,000,000 seconds. Check this start and the preceding timestamps.")
            jobs.append(Job(ids[job.name], runtime, needs, job.name in targets, queue_ms=queue))
        needs = tuple(ids[job.name] for job in groups[stage])
        previous = stage
        ready = last[stage]
    return jobs, stages
