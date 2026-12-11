"""Compare release attempts across commits with equivalent workflow YAML."""

import csv
import os
import subprocess
from collections import Counter
from dataclasses import dataclass
from html import escape
from io import StringIO
from pathlib import Path
from statistics import median
from typing import Optional, Union

from . import __version__
from .actions_capture import read_workflow_yaml
from .actions_topology import _matrix_limit
from .compare_runs import Run, Scenario, _CACHE_LABELS, _Timing, _p90, _seconds_cell, _timestamp, _utc, compare_attempts
from .csv_input import _error
from .prepare_runs import _draft_needs, _positive_id, _read_attempt, _read_cache, _run_records
from .report import format_seconds


@dataclass(frozen=True)
class _WorkflowGroup:
    commits: dict[tuple[str, str], str]
    runs: list[Run]
    limits: tuple


@dataclass
class _WorkflowBucket:
    path: Union[Path, str]
    workflow: dict
    attempts: dict
    commits: dict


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

    def csv_text(self, *, include_timestamps=False):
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
        if include_timestamps:
            columns.extend(("First job start (UTC)", "Gate finish (UTC)"))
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
                if include_timestamps:
                    row.extend((_utc(run.first_start), _utc(run.gate_finish)))
                row.extend((_seconds_cell(run.observed), _seconds_cell(run.baseline)))
                for projected in run.projected:
                    row.extend((_seconds_cell(projected), _seconds_cell(run.baseline - projected)))
                writer.writerow(row)
        return output.getvalue()

    def summary(self, *, markdown=False, selection=None):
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
        short = 8
        while len({sha[:short] for sha in commits}) < len(commits):
            short += 1
        start = _utc(min(run.first_start for run in runs))
        finish = _utc(max(run.gate_finish for run in runs))
        sources = selection.inputs if selection is not None else self.inputs[:1]
        files = [*(path.name for path in sources), self.workflow_source]
        if self.cache_path is not None:
            files.append(self.cache_path.name)
        lines.extend(("", f"Compared {_count(runs, 'attempt')} across {_count(commits, 'commit')} "
                     f"and {_count(self.groups, 'workflow group')}. Job times span {start} to {finish}.",
                     f"Inputs: {', '.join(map(label, files))}. Gatecurve {__version__}. Times and savings are in seconds. "
                     "P90 uses nearest rank. Observed gate time includes waits from the first job start to the gate finish."))
        if selection is None and self.workflow_id is not None:
            lines.append(f"Workflow ID: {self.workflow_id}.")
        if any(group.limits for group in self.groups):
            lines.append("Jobs outside the listed groups have unlimited slots. Ready jobs take slots by recorded start time, "
                         "then by job name.")
        if self.cache_job is not None:
            lines.append(f"Cache hit records are for {label(self.cache_job)}.")
        lines.append("")
        for scenario, name in zip(self.scenarios, scenario_names):
            lines.append(f"- {name} at {scenario.speedup}x: {', '.join(map(label, scenario.targets))}.")
        if selection is not None:
            lines.extend(("", *selection.selection_lines(markdown=markdown, include_inputs=False)))

        for number, (group, (observed, baseline, projected, winner)) in enumerate(zip(self.groups, group_stats), 1):
            start = min(run.first_start for run in group.runs).date()
            finish = max(run.gate_finish for run in group.runs).date()
            slots = ", ".join(str(limit) for limit in sorted({limit for limit, _ in group.limits})) or "unlimited"
            title = f"Workflow group {number} - {slots} slots - {start} to {finish} UTC"
            shas = sorted({sha.lower()[:short] for sha in group.commits.values()})
            if markdown:
                shas = [f"`{sha}`" for sha in shas]
            lines.extend(("", f"### {title}" if markdown else title, "",
                          f"{_count(group.runs, 'attempt').capitalize()}. Commits: {', '.join(shas)}."))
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
            if self.cache_job is not None:
                lines.extend(("", "Median gate time saved per attempt by cache hit.", ""))
                if markdown:
                    lines.extend((f"| Cache hit | Attempts | {scenario_names[0]} | {scenario_names[1]} |",
                                  "| --- | ---: | ---: | ---: |"))
                for flag in ("No", "Yes", "Unknown"):
                    subset = [run for run in group.runs if run.cache_hit == flag]
                    saved = [_display_seconds(median(run.baseline - run.projected[i] for run in subset))
                             if subset else "-" for i in range(len(self.scenarios))]
                    if markdown:
                        lines.append(f"| {flag} | {len(subset):,} | {saved[0]} | {saved[1]} |")
                    else:
                        values = ", ".join(f"{name}: {value}" + (" s" if subset else "")
                                           for name, value in zip(scenario_names, saved))
                        lines.append(f"{flag}: {_count(subset, 'attempt')}. {values}.")
        return "\n".join(lines)


def _count(items, unit):
    count = len(items)
    return f"{count:,} {unit}" + ("" if count == 1 else "s")


def _display_seconds(milliseconds):
    return ("-" if milliseconds < 0 else "") + format_seconds(abs(milliseconds))[:-2]


def _workflow_key(workflow, path=(), active=None):
    if not isinstance(workflow, (list, dict)):
        return type(workflow), repr(workflow)
    if active is None:
        active = set()
    if id(workflow) in active:
        raise ValueError("remove the recursive YAML alias.")
    active.add(id(workflow))
    try:
        if isinstance(workflow, list):
            return list, tuple(_workflow_key(value, path, active) for value in workflow)
        matrix_strategy = len(path) == 3 and path[0] == "jobs" and path[2] == "strategy" and "matrix" in workflow
        entries = []
        for key, value in workflow.items():
            if matrix_strategy and key == "max-parallel":
                value = _matrix_limit(value) or value
            entries.append((_workflow_key(key), _workflow_key(value, (*path, key), active)))
        # Matrix axis order can change the expanded names of unnamed jobs.
        ordered = path[:1] == ("jobs",) and path[2:4] == ("strategy", "matrix")
        return dict, tuple(entries) if ordered else frozenset(entries)
    finally:
        active.remove(id(workflow))


def _git_workflow(worktree, workflow_file, commit, runs_path, line):
    reference = f"{commit}:{workflow_file.as_posix()}"
    try:
        result = subprocess.run(
            ["git", "--no-replace-objects", "-C", str(worktree), "show", f"{commit}^{{commit}}:{workflow_file.as_posix()}"],
            capture_output=True, env={**os.environ, "GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": ""},
        )
    except FileNotFoundError as exc:
        raise _error(runs_path, line, "headSha", "Git is required for --git-worktree. Install Git or use --workflows.") from exc
    if result.returncode:
        raise _error(runs_path, line, "headSha", f"cannot read {reference} with git show in {worktree}. "
                     "Use a local checkout that contains this commit and workflow file, or use --workflows.")
    return result.stdout


def compare_monthly(runs_path, revisions, workflow_file, gate, scenarios, cache_path, cache_job, *,
                    parallel_limits=(), git_worktree=None, other_attempts=(), records=None):
    """Read one local month and compare runs within each workflow configuration."""
    if workflow_file.anchor or not workflow_file.parts or ".." in workflow_file.parts:
        raise ValueError("--workflow-file needs a relative path inside each commit directory or checkout, such as release.yml.")
    if (cache_job is None) != (cache_path is None):
        raise ValueError("Use --cache and --cache-job together to include recorded cache hits.")

    workflow_id = None
    workflows = {}
    buckets = {}
    contents = {}
    inputs = [runs_path]
    if git_worktree is not None:
        inputs.append(git_worktree / workflow_file)
        source = f"{git_worktree.name or '.'}/{workflow_file.as_posix()} at each commit"
    else:
        source = f"{revisions.name or '.'}/<sha>/{workflow_file.as_posix()}"
    for line, commit, key, payload in _run_records(runs_path, records=records):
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
            if git_worktree is not None:
                path = f"{git_worktree} ({commit}:{workflow_file.as_posix()})"
                content = _git_workflow(git_worktree, workflow_file, commit, runs_path, line)
            else:
                path = revisions / commit / workflow_file
                inputs.append(path)
                try:
                    content = path.read_bytes()
                except OSError as exc:
                    raise _error(runs_path, line, "headSha",
                                 f"cannot read the workflow for {commit} at {path}. Save this commit's YAML there.") from exc
            if content not in contents:
                try:
                    workflow = read_workflow_yaml(content, actions_scalars=True)
                    if not isinstance(workflow, dict) or not isinstance(workflow.get("jobs"), dict) or not workflow["jobs"]:
                        raise ValueError("add the nonempty jobs mapping from the matching workflow.")
                    shape = _workflow_key(workflow)
                except (ValueError, RecursionError) as exc:
                    raise _error(runs_path, line, "headSha", f"{path}: {exc} Use the matching workflow YAML.") from exc
                if shape not in buckets:
                    buckets[shape] = _WorkflowBucket(path, workflow, {}, {})
                contents[content] = buckets[shape]
            workflows[commit] = contents[content]
        bucket = workflows[commit]
        bucket.attempts[key] = _read_attempt(runs_path, line, key, payload)
        bucket.commits[tuple(map(str, key))] = payload["headSha"]
    if not buckets:
        raise _error(runs_path, 1, "databaseId", "add at least one complete run attempt to the JSONL file.")

    cache = {}
    if cache_path is not None:
        jobs = {(str(run_id), str(attempt), name)
                for bucket in buckets.values()
                for (run_id, attempt), record in bucket.attempts.items()
                for name in record.jobs}
        cache = _read_cache(cache_path, jobs, set(other_attempts))
    groups = []
    for bucket in buckets.values():
        path, attempts, commits = bucket.path, bucket.attempts, bucket.commits
        needs, inferred = _draft_needs(
            path, runs_path, attempts, workflow=bucket.workflow, require_parallel_limits=not parallel_limits,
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
        groups.append(_WorkflowGroup(commits, runs, limits))

    groups.sort(key=lambda group: (min(run.first_start for run in group.runs), min(group.commits.values()).lower()))
    if cache_path is not None:
        inputs.append(cache_path)
    return MonthlyComparison(groups, gate, tuple(scenarios), cache_job, source, workflow_id, tuple(inputs), cache_path)
