"""Compare release attempts across commits with identical workflow files."""

import csv
from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
from html import escape
from io import StringIO
from pathlib import Path
from typing import Optional

from . import __version__
from .compare_runs import Run, Scenario, _CACHE_LABELS, _Timing, _p90, _seconds_cell, _timestamp, _utc, compare_attempts
from .csv_input import _error
from .prepare_runs import _draft_needs, _positive_id, _read_attempt, _read_cache, _run_records
from .report import format_seconds


@dataclass(frozen=True)
class _WorkflowGroup:
    digest: str
    commits: dict[tuple[str, str], str]
    runs: list[Run]
    limits: tuple


@dataclass(frozen=True)
class MonthlyComparison:
    groups: list[_WorkflowGroup]
    gate: str
    scenarios: tuple[Scenario, ...]
    cache_job: Optional[str]
    workflow_source: str
    workflow_id: Optional[int]
    inputs: tuple[Path, ...]
    cache_path: Optional[Path]

    def csv_text(self):
        runs = [run for group in self.groups for run in group.runs]
        include_urls = any(run.run_url for run in runs)
        include_cache = any(run.cache_hit in {"Yes", "No"} for run in runs)
        output = StringIO(newline="")
        output.write("\ufeff")
        writer = csv.writer(output)
        columns = ["Workflow group", "Commit SHA", "Run ID", "Run attempt"]
        if include_urls:
            columns.append("Run URL")
        if include_cache:
            columns.append("Cache hit")
        columns.extend(("Observed gate time (s)", "Modeled baseline (s)"))
        for scenario in self.scenarios:
            columns.extend((f"Scenario {scenario.name} gate time (s)", f"Scenario {scenario.name} saving (s)"))
        writer.writerow(columns)

        for number, group in enumerate(self.groups, 1):
            for run in group.runs:
                row = [number, group.commits[run.key], *run.key]
                if include_urls:
                    row.append(run.run_url)
                if include_cache:
                    row.append(run.cache_hit)
                row.extend((_seconds_cell(run.observed), _seconds_cell(run.baseline)))
                for projected in run.projected:
                    row.extend((_seconds_cell(projected), _seconds_cell(run.baseline - projected)))
                writer.writerow(row)
        return output.getvalue()

    def summary(self, *, markdown=False):
        group_stats = []
        outcomes = Counter()
        runs = [run for group in self.groups for run in group.runs]

        def label(value):
            text = " ".join(value.splitlines())
            return escape(text).replace("\\", "\\\\").replace("|", r"\|") if markdown else text

        scenario_names = [label(scenario.name) for scenario in self.scenarios]
        outcomes_text = {
            0: scenario_names[0],
            1: scenario_names[1],
            "tie": "Both scenarios tie",
            "none": "Neither scenario lowers P90",
        }
        for group in self.groups:
            observed = _p90([run.observed for run in group.runs])
            baseline = _p90([run.baseline for run in group.runs])
            projected = [_p90(values) for values in zip(*(run.projected for run in group.runs))]
            best = min(projected)
            if best >= baseline:
                winner = "none"
            elif projected[0] == projected[1]:
                winner = "tie"
            else:
                winner = projected.index(best)
            outcomes[winner] += 1
            group_stats.append((observed, baseline, projected, winner))

        gate = label(self.gate)
        if len(self.groups) == 1:
            _, baseline, projected, winner = group_stats[0]
            best = format_seconds(min(projected))
            if winner == "none":
                conclusion = f"Neither scenario lowers modeled P90 for {gate}. The baseline is {format_seconds(baseline)}."
            elif winner == "tie":
                conclusion = f"Both scenarios have a modeled P90 of {best} for {gate}."
            else:
                drop = format_seconds(baseline - min(projected))
                conclusion = f"Lowest modeled P90 for {gate} is {best} with {outcomes_text[winner]} (down {drop})."
        else:
            result = ", ".join(f"{outcomes_text[winner]} in {outcomes[winner]:,}" for winner in outcomes_text
                               if outcomes[winner])
            conclusion = f"Lowest modeled P90 by workflow group for {gate}: {result}."
        lines = [conclusion]
        commits = {sha.lower() for group in self.groups for sha in group.commits.values()}
        start = _utc(min(run.first_start for run in runs))
        finish = _utc(max(run.gate_finish for run in runs))
        files = [self.inputs[0].name, self.workflow_source]
        if self.cache_path is not None:
            files.append(self.cache_path.name)
        lines.extend(("", f"Compared {_count(runs, 'attempt')} across {_count(commits, 'commit')} "
                     f"and {_count(self.groups, 'workflow group')}. Job times span {start} to {finish}.",
                     f"Inputs: {', '.join(map(label, files))}. Gatecurve {__version__}. Times and savings are in seconds. "
                     "P90 uses nearest rank. Observed gate time includes waits from the first job start to the gate finish."))
        if self.workflow_id is not None:
            lines.append(f"Workflow ID: {self.workflow_id}.")
        if any(group.limits for group in self.groups):
            lines.append("Jobs outside the listed groups have unlimited slots. Ready jobs take slots by recorded start time, "
                         "then by job name.")
        if self.cache_job is not None:
            lines.append(f"Cache hit records are for {label(self.cache_job)}.")
        lines.append("")
        for scenario, name in zip(self.scenarios, scenario_names):
            lines.append(f"- {name} at {scenario.speedup}x: {', '.join(map(label, scenario.targets))}.")

        for number, (group, (observed, baseline, projected, winner)) in enumerate(zip(self.groups, group_stats), 1):
            title = f"Workflow group {number}"
            lines.extend(("", f"### {title}" if markdown else title, "",
                          f"{_count(group.runs, 'attempt').capitalize()} across "
                          f"{_count({sha.lower() for sha in group.commits.values()}, 'commit')}. "
                          f"Workflow SHA-256: {group.digest}."))
            result = outcomes_text[winner]
            lines.append(f"{result} has the lowest modeled P90." if isinstance(winner, int) else f"{result}.")
            if group.limits:
                lines.append("")
                for limit, jobs in group.limits:
                    lines.append(f"- At most {limit} in parallel: {', '.join(map(label, jobs))}.")
            metrics = [("Observed gate time", observed, "", ""), ("Modeled baseline", baseline, "", "")]
            for index, (name, p90) in enumerate(zip(scenario_names, projected)):
                no_saving = sum(run.projected[index] >= run.baseline for run in group.runs)
                metrics.append((name, p90, _display_seconds(baseline - p90), str(no_saving)))
            lines.append("")
            if markdown:
                lines.extend(("| Gate time | P90 | P90 drop | Attempts with no saving |",
                              "| --- | ---: | ---: | ---: |"))
                lines.extend(f"| {name} | {_display_seconds(p90)} | {drop} | {no_saving} |"
                             for name, p90, drop, no_saving in metrics)
            else:
                for name, p90, drop, no_saving in metrics:
                    detail = f" (drop {drop} s, {no_saving} attempts with no saving)" if drop else ""
                    lines.append(f"{name} P90: {format_seconds(p90)}{detail}.")
        return "\n".join(lines)


def _count(items, unit):
    count = len(items)
    return f"{count:,} {unit}" + ("" if count == 1 else "s")


def _display_seconds(milliseconds):
    return ("-" if milliseconds < 0 else "") + format_seconds(abs(milliseconds))[:-2]


def compare_monthly(runs_path, revisions, workflow_file, gate, scenarios, cache_path, cache_job, *, parallel_limits=()):
    """Read one local month and compare runs within each exact workflow revision."""
    if workflow_file.anchor or not workflow_file.parts or ".." in workflow_file.parts:
        raise ValueError("--workflow-file needs a relative path inside each commit directory, such as release.yml.")
    if (cache_job is None) != (cache_path is None):
        raise ValueError("Use --cache and --cache-job together to include recorded cache hits.")

    workflow_id = None
    workflows = {}
    buckets = {}
    for line, commit, key, payload in _run_records(runs_path):
        if commit is None:
            raise _error(runs_path, line, "headSha", "include the full commit SHA. Export headSha with gh.")
        if payload.get("status", "completed") != "completed":
            raise _error(runs_path, line, "status",
                         "include only completed attempts. Run collect-runs or re-export this attempt after it finishes.")
        if "workflowDatabaseId" in payload:
            current_id = _positive_id(runs_path, line, "workflowDatabaseId", payload["workflowDatabaseId"])
            if workflow_id is not None and current_id != workflow_id:
                raise _error(runs_path, line, "workflowDatabaseId",
                             f"workflow {current_id} differs from {workflow_id}. Collect runs for one workflow.")
            workflow_id = current_id
        if commit not in workflows:
            path = revisions / commit / workflow_file
            try:
                content = path.read_bytes()
            except (FileNotFoundError, NotADirectoryError, IsADirectoryError) as exc:
                raise _error(runs_path, line, "headSha",
                             f"no workflow file for {commit} at {path}. Save this commit's YAML there.") from exc
            workflows[commit] = path, content
            if content not in buckets:
                buckets[content] = path, {}, {}
        _, content = workflows[commit]
        _, attempts, commits = buckets[content]
        attempts[key] = _read_attempt(runs_path, line, key, payload)
        commits[tuple(map(str, key))] = payload["headSha"]
    if not buckets:
        raise _error(runs_path, 1, "databaseId", "add at least one complete run attempt to the JSONL file.")

    cache = {}
    if cache_path is not None:
        jobs = {(str(run_id), str(attempt), name)
                for _, attempts, _ in buckets.values()
                for (run_id, attempt), record in attempts.items()
                for name in record.jobs}
        cache = _read_cache(cache_path, jobs, set())
    groups = []
    for content in sorted(buckets, key=lambda data: (sha256(data).digest(), data)):
        path, attempts, commits = buckets[content]
        needs, inferred = _draft_needs(
            path, runs_path, attempts, workflow_bytes=content, require_parallel_limits=not parallel_limits,
        )
        limits = tuple(parallel_limits) if parallel_limits else inferred
        timings = {}
        for attempt_key, record in attempts.items():
            key = tuple(map(str, attempt_key))
            timings[key] = {
                name: _Timing(_timestamp(runs_path, record.line, "startedAt", job.start),
                              _timestamp(runs_path, record.line, "completedAt", job.finish), job.duration_ms,
                              _CACHE_LABELS[cache.get((*key, name), "")] if name == cache_job else "", "", record.url)
                for name, job in record.jobs.items()
            }
        runs = compare_attempts(timings, path, needs, gate, scenarios, cache_job, parallel_limits=limits)
        groups.append(_WorkflowGroup(sha256(content).hexdigest(), commits, runs, limits))

    inputs = (runs_path, *(path for path, _ in workflows.values()))
    if cache_path is not None:
        inputs += (cache_path,)
    source = f"{revisions.name or '.'}/<sha>/{workflow_file.as_posix()}"
    return MonthlyComparison(groups, gate, tuple(scenarios), cache_job, source, workflow_id, inputs, cache_path)
