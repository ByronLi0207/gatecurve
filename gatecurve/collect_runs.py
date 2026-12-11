"""Assemble monthly Actions attempts from saved GitHub CLI exports."""

import json
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime
from html import escape
from pathlib import Path
from urllib.parse import urlsplit

from . import __version__
from .actions_capture import _REPOSITORY
from .compare_runs import _POSITIVE_INTEGER, _timestamp
from .csv_input import _error
from .prepare_runs import _attempt_url, _head_sha, _jsonl_objects, _positive_id, _read_jobs


_JOB_FIELDS = ("databaseId", "name", "status", "conclusion", "startedAt", "completedAt")


@dataclass(frozen=True)
class _Listing:
    latest: int
    sha: str
    workflow: int
    url: str
    created_at: str
    day: date
    failure: str


@dataclass(frozen=True)
class Collection:
    records: tuple[tuple[int, dict], ...]
    commits: Counter
    excluded: list[tuple[int, int, str]]
    inputs: tuple[Path, Path]
    context: str

    @property
    def jsonl(self):
        return "".join(json.dumps(row, ensure_ascii=True, separators=(",", ":")) + "\n"
                       for _, row in self.records)

    @property
    def scope(self):
        list_path, details_path = self.inputs
        return f"Inputs: {list_path.name}, {details_path.name}. Gatecurve {__version__}. {self.context}"

    def selection_lines(self, *, markdown=False, include_inputs=True, include_commits=False):
        conclusion = f"Excluded {_count(len(self.excluded), 'attempt')}."
        if include_inputs:
            attempts = _count(sum(self.commits.values()), "attempt")
            commits = _count(len(self.commits), "commit")
            conclusion = f"Collected {attempts} across {commits}. {conclusion}"
        scope = self.scope if include_inputs else self.context
        lines = [conclusion, "", _cell(scope) if markdown else scope]
        if include_commits and self.commits:
            lines.append("")
            if markdown:
                lines.extend(("| Commit SHA | Attempts |", "| --- | ---: |"))
                lines.extend(f"| `{sha}` | {count} |" for sha, count in self.commits.items())
            else:
                lines.extend(f"Commit {sha}: {_count(count, 'attempt')}" for sha, count in self.commits.items())
        if self.excluded:
            lines.append("")
            if markdown:
                lines.extend(("| Run ID | Run attempt | Why it was excluded |", "| --- | ---: | --- |"))
                lines.extend(f"| {run_id} | {attempt} | {_cell(reason)} |" for run_id, attempt, reason in self.excluded)
            else:
                lines.extend(f"Run {run_id}, attempt {attempt}: {reason}" for run_id, attempt, reason in self.excluded)
        return lines

    def summary(self, *, markdown=False):
        return "\n".join(self.selection_lines(markdown=markdown, include_commits=True))


def _count(count, name):
    return f"{count} {name}" + ("" if count == 1 else "s")


def _cell(text):
    return escape(text).replace("\\", "\\\\").replace("|", "\\|").replace("`", "\\`").replace("\n", " ")


def _date(flag, value):
    for form in ("%Y-%m-%d", "%m/%d/%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(value.strip(), form).date()
        except ValueError:
            pass
    raise ValueError(f"{flag} {value!r}: use a date like 2026-11-30 or 11/30/2026.")


def _identity(path, line, row, repository):
    run_id = _positive_id(path, line, "databaseId", row.get("databaseId"))
    attempt = _positive_id(path, line, "attempt", row.get("attempt"))
    sha = _head_sha(path, line, row.get("headSha"))
    workflow = _positive_id(path, line, "workflowDatabaseId", row.get("workflowDatabaseId"))
    url = _attempt_url(path, line, row.get("url"), run_id, attempt)
    parsed = urlsplit(url)
    owner_repo = "/".join(parsed.path.split("/")[1:3])
    if owner_repo.casefold() != repository.casefold() or parsed.username is not None:
        raise _error(path, line, "url", f"include the Actions run link from {repository}. Re-export with --repo.")
    return run_id, attempt, sha, workflow, url


def _unsuccessful(path, line, row):
    status = row.get("status")
    if not isinstance(status, str) or not status:
        raise _error(path, line, "status", "include the workflow status. Re-export the status field with gh.")
    if status != "completed":
        return f"Workflow status is {status!r}. Collect it again after it finishes."
    conclusion = row.get("conclusion")
    if conclusion != "success":
        return f"Workflow conclusion is {conclusion!r}. Use a successful attempt."
    return ""


def _job_names(row):
    jobs = row.get("jobs")
    if not isinstance(jobs, list):
        return set()
    return {job["name"] for job in jobs if isinstance(job, dict) and isinstance(job.get("name"), str)}


def collect_runs(list_path, details_path, repository, workflow, from_date, through_date):
    """Return one JSONL export and the review summary from two local files."""
    if not _REPOSITORY.fullmatch(repository) or repository.rsplit("/", 1)[-1] in {".", ".."}:
        raise ValueError("--repository must have the form OWNER/REPO.")
    if not _POSITIVE_INTEGER.fullmatch(str(workflow)):
        raise ValueError("--workflow needs the numeric workflowDatabaseId from the run list.")
    workflow = int(workflow)
    start = _date("--from-date", from_date)
    finish = _date("--through-date", through_date)
    if finish < start:
        raise ValueError("--through-date must be on or after --from-date.")

    runs = {}
    for line, row in _jsonl_objects(list_path, jq_filter="'.[]'"):
        run_id, attempt, sha, workflow_id, url = _identity(list_path, line, row, repository)
        if run_id in runs:
            raise _error(list_path, line, "databaseId", f"run {run_id} appears more than once. Keep one latest row per run.")
        # GitHub's standard limit is the first attempt plus 50 reruns.
        if attempt > 51:
            raise _error(list_path, line, "attempt", "use a latest attempt from 1 through 51. Re-export the run list.")
        created = row.get("createdAt")
        if not isinstance(created, str):
            raise _error(list_path, line, "createdAt", "include the run creation timestamp. Re-export createdAt with gh.")
        day = _timestamp(list_path, line, "createdAt", created).date()
        runs[run_id] = _Listing(attempt, sha, workflow_id, url, created, day, _unsuccessful(list_path, line, row))

    details = {}
    excluded = {}
    for line, row in _jsonl_objects(details_path):
        run_id, attempt, sha, workflow_id, url = _identity(details_path, line, row, repository)
        key = run_id, attempt
        if key in details or key in excluded:
            raise _error(details_path, line, "attempt", f"run {run_id} attempt {attempt} appears more than once. Export it once.")
        listed = runs.get(run_id)
        if listed is None or attempt > listed.latest:
            excluded[key] = "Attempt is absent from the saved run list. Save a fresh run list if it belongs in this window."
            continue
        if workflow_id != listed.workflow:
            raise _error(details_path, line, "workflowDatabaseId", "workflow differs from the run list. Re-export the exact attempt.")
        if sha != listed.sha:
            raise _error(details_path, line, "headSha", "commit differs from the run list. Re-export the exact attempt.")
        if urlsplit(url).netloc.casefold() != urlsplit(listed.url).netloc.casefold():
            raise _error(details_path, line, "url", "host differs from the run list. Re-export from the same host.")
        details[key] = line, row, url

    included = []
    for run_id, listed in sorted(runs.items()):
        original = details.get((run_id, 1))
        original_names = _job_names(original[1]) if original else set()
        for attempt in range(1, listed.latest + 1):
            key = run_id, attempt
            detail = details.get(key)
            if listed.workflow != workflow:
                reason = f"Run belongs to workflow {listed.workflow}."
            elif not start <= listed.day <= finish:
                reason = f"Run was created on {listed.day} UTC, outside the selected dates."
            elif detail is None:
                known_reason = listed.failure if attempt == listed.latest else ""
                reason = known_reason or "No saved job details. Export this exact attempt."
            else:
                line, row, url = detail
                reason = _unsuccessful(details_path, line, row)
                if not reason:
                    try:
                        jobs = _read_jobs(details_path.name, line, row.get("jobs"))
                    except ValueError as exc:
                        reason = str(exc)
                    else:
                        missing_jobs = original_names - jobs.keys()
                        if missing_jobs:
                            reason = f"Rerun is missing {min(missing_jobs)!r} from attempt 1. Use a full rerun."
                        else:
                            included.append((line, {
                                "databaseId": run_id, "attempt": attempt, "headSha": listed.sha, "workflowDatabaseId": workflow,
                                "createdAt": listed.created_at, "url": url, "conclusion": "success",
                                "jobs": [{field: job[field] for field in _JOB_FIELDS if field in job} for job in row["jobs"]],
                            }))
            if reason:
                excluded[key] = reason

    included.sort(key=lambda record: record[1]["headSha"])
    context = f"{repository}, workflow {workflow}. Run creation dates {start} through {finish}, inclusive in UTC."
    return Collection(tuple(included), Counter(row["headSha"] for _, row in included),
                      [(run, attempt, reason) for (run, attempt), reason in sorted(excluded.items())],
                      (list_path, details_path), context)
