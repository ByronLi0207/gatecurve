"""Turn local GitHub CLI exports into inputs for compare-runs."""

import csv
import json
import re
from dataclasses import dataclass
from datetime import timedelta
from io import StringIO
from urllib.parse import urlsplit, urlunsplit

from .actions_capture import read_workflow_yaml
from .actions_topology import infer_draft_plan
from .compare_runs import _POSITIVE_INTEGER, _seconds_cell, _timestamp, _utc
from .core import _MAX_DURATION_MS
from .csv_input import _check_encoding, _error, _rows


_JOB_COLUMNS = ("run_id", "run_attempt", "job_name", "started_at_utc", "completed_at_utc", "wall_seconds", "job_id")
_CACHE_COLUMNS = ("run_id", "run_attempt", "job_name", "cache_hit")
_CACHE_FLAGS = {"true": "true", "1": "true", "false": "false", "0": "false", "": ""}
_RUN_PATH = re.compile(r"/[^/]+/[^/]+/actions/runs/([0-9]+)(?:/attempts/([0-9]+))?/?")


@dataclass(frozen=True)
class _Job:
    id: int
    start: str
    finish: str
    duration_ms: int


@dataclass(frozen=True)
class _Attempt:
    line: int
    url: str
    jobs: dict[str, _Job]


def _positive_id(path, line, field, value):
    if type(value) is not int or value < 1:
        raise _error(path, line, field, "expected a positive JSON integer. Export the identifier with gh run view.")
    return value


def _attempt_url(path, line, value, run_id, attempt):
    if value is None or value == "":
        return ""
    if isinstance(value, str) and not any(char.isspace() for char in value):
        try:
            url = urlsplit(value)
            match = _RUN_PATH.fullmatch(url.path)
            if url.scheme == "https" and url.hostname and match and match[1] == str(run_id):
                if match[2] == str(attempt):
                    return value
                if match[2] is None:
                    attempt_path = f"{url.path.rstrip('/')}/attempts/{attempt}"
                    return urlunsplit(url._replace(path=attempt_path))
        except ValueError:
            pass
    raise _error(path, line, "url", "use the HTTPS Actions link for this run and exact attempt, or omit url.")


def _read_jobs(path, line, jobs):
    if not isinstance(jobs, list) or not jobs:
        raise _error(path, line, "jobs", "include a nonempty jobs array with every job in this attempt.")
    timings = {}
    ids = set()
    for index, job in enumerate(jobs, 1):
        field = f"jobs[{index}]"
        if not isinstance(job, dict):
            raise _error(path, line, field, "expected a job object. Export jobs with gh run view.")
        job_id = _positive_id(path, line, f"{field}.databaseId", job.get("databaseId"))
        if job_id in ids:
            raise _error(path, line, f"{field}.databaseId", f"repeated job ID {job_id}. Export each job once.")
        name = job.get("name")
        if not isinstance(name, str) or not name or name != name.strip():
            raise _error(path, line, f"{field}.name", "use a nonempty job name with no surrounding spaces.")
        if name in timings:
            raise _error(path, line, f"{field}.name", f"repeated job name {name!r}. Use unique workflow display names.")
        if job.get("status", "completed") != "completed":
            raise _error(path, line, f"{field}.status", "include only completed jobs. Re-export the attempt after it finishes.")
        if job.get("conclusion") != "success":
            raise _error(path, line, f"{field}.conclusion", "include only successful jobs. Remove this entire attempt.")

        start_field, finish_field = f"{field}.startedAt", f"{field}.completedAt"
        started_at, completed_at = job.get("startedAt"), job.get("completedAt")
        start = _timestamp(path, line, start_field, started_at if isinstance(started_at, str) else "")
        finish = _timestamp(path, line, finish_field, completed_at if isinstance(completed_at, str) else "")
        elapsed = (finish - start) // timedelta(microseconds=1)
        if elapsed < 0:
            raise _error(path, line, finish_field, "use a completion at or after this job's start.")
        if elapsed % 1000 or elapsed // 1000 > _MAX_DURATION_MS:
            raise _error(path, line, finish_field,
                         f"use timestamps with a duration in whole milliseconds, up to {_MAX_DURATION_MS // 1000:,} seconds.")
        timings[name] = _Job(job_id, _utc(start), _utc(finish), elapsed // 1000)
        ids.add(job_id)
    return timings


def _read_runs(path):
    attempts = {}
    with path.open("rb") as stream:
        for line, raw in enumerate(stream, 1):
            try:
                record = raw.decode("utf-8-sig" if line == 1 else "utf-8").rstrip()
            except UnicodeDecodeError as exc:
                raise _error(path, line, exc.start + 1, "invalid UTF-8. Save the export as UTF-8 JSONL.") from exc
            if not record:
                continue
            try:
                payload = json.loads(record)
            except json.JSONDecodeError as exc:
                raise _error(path, line, exc.colno, "use one JSON object per line. Export with --jq .") from exc
            if not isinstance(payload, dict):
                raise _error(path, line, 1, "use one JSON object per line. Export with --jq .")
            run_id = _positive_id(path, line, "databaseId", payload.get("databaseId"))
            attempt = _positive_id(path, line, "attempt", payload.get("attempt"))
            key = run_id, attempt
            if key in attempts:
                raise _error(path, line, "attempt",
                             f"run {run_id} attempt {attempt} first appeared on line {attempts[key].line}. Include it only once.")
            if payload.get("conclusion", "success") != "success":
                raise _error(path, line, "conclusion", "include only complete successful attempts. Remove this entire attempt.")
            url = _attempt_url(path, line, payload.get("url"), run_id, attempt)
            attempts[key] = _Attempt(line, url, _read_jobs(path, line, payload.get("jobs")))
    if not attempts:
        raise _error(path, 1, "databaseId", "add at least one complete run attempt to the JSONL file.")
    return attempts


def _draft_needs(path, run_path, attempts):
    (run_id, _), first = next(iter(attempts.items()))
    rows = [
        {"id": job.id, "run_id": run_id, "name": name, "status": "completed", "conclusion": "success",
         "started_at": job.start, "completed_at": job.finish}
        for name, job in first.jobs.items()
    ]
    try:
        workflow = read_workflow_yaml(path.read_bytes())
        plan, warnings = infer_draft_plan(workflow, {"jobs": rows, "total_count": len(rows)})
    except ValueError as exc:
        raise ValueError(f"{path}: {exc}") from exc
    if warnings:
        details = " ".join(warnings)
        raise _error(run_path, first.line, "jobs",
                     f"{path}: {details} Use the matching workflow revision with literal job names and prerequisites.")

    names = {job["id"]: job["name"] for job in plan["jobs"]}
    needs = {job["name"]: [names[parent] for parent in job["needs"]] for job in plan["jobs"]}
    for (run_id, attempt), record in attempts.items():
        missing = needs.keys() - record.jobs.keys()
        extra = record.jobs.keys() - needs.keys()
        if missing or extra:
            differences = []
            if missing:
                differences.append(f"missing {min(missing)!r}")
            if extra:
                differences.append(f"unexpected {min(extra)!r}")
            detail = ", ".join(differences)
            raise _error(run_path, record.line, "jobs", f"run {run_id} attempt {attempt}: {detail}. "
                         f"Export every job for the same workflow revision as {path}.")
    return needs


def _read_cache(path, jobs):
    cache = {}
    with path.open(encoding="utf-8-sig", errors="surrogateescape", newline="") as stream:
        rows = _rows(stream, path)
        line, header = next(rows, (1, []))
        _check_encoding(path, line, header)
        header = ["_".join(cell.casefold().split()) for cell in header]
        for index, column in enumerate(header):
            if not column or column in header[:index]:
                raise _error(path, line, index + 1, "give each column a unique, nonempty header.")
        for column in _CACHE_COLUMNS:
            if column not in header:
                raise _error(path, line, column, f"missing required header. Add {column} to the cache export.")

        for line, cells in rows:
            if not any(cells):
                continue
            _check_encoding(path, line, cells, header)
            if len(cells) < len(header):
                raise _error(path, line, header[len(cells)], "missing field. Include a field for each header.")
            if len(cells) > len(header):
                raise _error(path, line, len(header) + 1, "unexpected field. Quote values containing commas.")
            row = dict(zip(header, cells))
            key = row["run_id"], row["run_attempt"], row["job_name"]
            for column in ("run_id", "run_attempt"):
                if _POSITIVE_INTEGER.fullmatch(row[column]) is None:
                    raise _error(path, line, column, "enter a positive whole number without commas.")
            if key not in jobs:
                raise _error(path, line, "job_name", "the run ID, attempt and job name must match a job in the JSONL file.")
            if key in cache:
                raise _error(path, line, "job_name", "record the cache hit only once per run, attempt and job.")
            flag = row["cache_hit"].casefold()
            if flag not in _CACHE_FLAGS:
                raise _error(path, line, "cache_hit", "enter true or false (or 1 or 0). Leave unknown values blank.")
            cache[key] = _CACHE_FLAGS[flag]
    return cache


def prepare_runs(runs_path, workflow_path, cache_path):
    attempts = _read_runs(runs_path)
    needs = _draft_needs(workflow_path, runs_path, attempts)
    rows = [
        (str(run_id), str(attempt), name, job.start, job.finish, _seconds_cell(job.duration_ms), job.id, record.url)
        for (run_id, attempt), record in attempts.items()
        for name, job in record.jobs.items()
    ]
    cache = _read_cache(cache_path, {row[:3] for row in rows}) if cache_path is not None else {}
    include_cache = any(cache.values())
    include_url = any(row[-1] for row in rows)
    output = StringIO(newline="")
    writer = csv.writer(output)
    columns = list(_JOB_COLUMNS)
    if include_cache:
        columns.append("cache_hit")
    if include_url:
        columns.append("run_url")
    writer.writerow(columns)
    for row in rows:
        values = list(row[:-1])
        if include_cache:
            values.append(cache.get(row[:3], ""))
        if include_url:
            values.append(row[-1])
        writer.writerow(values)
    return "\ufeff" + output.getvalue(), needs, len(attempts), len(rows)
