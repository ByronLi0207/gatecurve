"""Compare two fixed speedups at the same gate across recorded CI attempts."""

import csv
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from fractions import Fraction
from html import escape
from io import StringIO
from statistics import median

from .core import Job, Workflow, _DependencyCycle, _scalar_makespan
from .csv_input import _check_encoding, _error, _milliseconds, _rows
from .formats import read_json
from .report import format_seconds


_HEADERS = ("run_id", "run_attempt", "job_name", "started_at_utc", "completed_at_utc", "wall_seconds")
_CSV_COLUMNS = (
    "Run ID", "Run attempt", "Run URL", "Workflow name", "Gate job", "First job start (UTC)", "Gate finish (UTC)",
    "Cache job", "Cache hit", "Observed gate time (s)", "Modeled baseline (s)",
    "Scenario 1", "Scenario 1 gate time (s)", "Scenario 1 saving (s)",
    "Scenario 2", "Scenario 2 gate time (s)", "Scenario 2 saving (s)",
)
_POSITIVE_INTEGER = re.compile(r"[0-9]*[1-9][0-9]*")
_EXCEL_DATES = (
    "%m/%d/%Y %H:%M:%S", "%m/%d/%Y %H:%M", "%m/%d/%Y %I:%M:%S %p", "%m/%d/%Y %I:%M %p",
    "%Y/%m/%d %H:%M:%S", "%Y/%m/%d %H:%M",
)
_CACHE_LABELS = {"true": "Yes", "1": "Yes", "false": "No", "0": "No", "": "Unknown"}


@dataclass(frozen=True)
class Scenario:
    name: str
    speedup: str
    retained: Fraction
    targets: tuple[str, ...]


@dataclass(frozen=True)
class _Timing:
    start: datetime
    finish: datetime
    duration_ms: int
    cache_hit: str
    workflow_name: str
    run_url: str


@dataclass(frozen=True)
class Run:
    key: tuple[str, str]
    workflow_name: str
    first_start: datetime
    gate_finish: datetime
    cache_hit: str
    observed: Fraction
    baseline: Fraction
    projected: tuple[Fraction, Fraction]
    run_url: str = ""


def _topology(path, gate):
    try:
        needs = read_json(path)
    except ValueError as exc:
        raise ValueError(f"{path}: {exc}. Check the JSON dependency map.") from exc
    if not isinstance(needs, dict) or not needs:
        raise ValueError(f"{path}: enter a JSON object mapping each job name to an array of prerequisite job names")
    if gate not in needs:
        raise ValueError(f"{path}: gate job {gate!r} is missing. Use an exact job name for --finish-at.")
    # The export uses display names, while the workflow model uses short IDs.
    ids = {name: f"j{index}" for index, name in enumerate(needs)}
    names = {job_id: name for name, job_id in ids.items()}
    jobs = []
    for name, parents in needs.items():
        if not name or name.strip() != name:
            raise ValueError(f"{path}: invalid job name {name!r}. Use a nonempty name without surrounding spaces.")
        if not isinstance(parents, list) or any(not isinstance(parent, str) or parent not in ids for parent in parents):
            raise ValueError(f"{path}: job {name!r} needs an array of job names defined in the dependency map")
        if len(set(parents)) != len(parents):
            raise ValueError(f"{path}: job {name!r} has repeated prerequisites. List each prerequisite once.")
        jobs.append(Job(ids[name], 0, tuple(ids[parent] for parent in parents)))
    try:
        workflow = Workflow(tuple(jobs))
    except _DependencyCycle as exc:
        raise ValueError(f"{path}: job {names[exc.job_id]!r} is in a dependency cycle. Correct the prerequisites.") from exc
    except ValueError as exc:
        raise ValueError(f"{path}: {exc}") from exc

    required = {ids[gate]}
    for job in reversed(workflow._ordered):
        if job.id in required:
            required.update(job.needs)
    return ids, names, tuple(job for job in workflow.jobs if job.id in required)


def _timestamp(path, line, column, text):
    value = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
    # Python 3.9 expects ISO fractional seconds with exactly 3 or 6 digits.
    value = re.sub(r"(?<=\d\d:\d\d:\d\d)\.(\d{1,6})(?!\d)", lambda match: "." + match[1].ljust(6, "0"), value)
    if len(value) >= 16 and value[10] in "T ":
        try:
            date = datetime.fromisoformat(value)
            return date.replace(tzinfo=timezone.utc) if date.tzinfo is None else date.astimezone(timezone.utc)
        except (ValueError, OverflowError):
            pass
    for pattern in _EXCEL_DATES:
        try:
            return datetime.strptime(text, pattern).replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    raise _error(path, line, column, "use an ISO timestamp like 2026-12-01T14:30:00Z or a UTC date and time like 12/01/2026 14:30:00")


def _read_attempts(path, job_ids, cache_job):
    attempts = {}
    first_lines = {}
    with path.open(encoding="utf-8-sig", errors="surrogateescape", newline="") as stream:
        rows = _rows(stream, path)
        header_line, header = next(rows, (1, []))
        _check_encoding(path, header_line, header)
        header = ["_".join(cell.casefold().split()) for cell in header]
        for index, column in enumerate(header):
            if not column or column in header[:index]:
                raise _error(path, header_line, index + 1, "give each column a unique, nonempty header")
        required = (*_HEADERS, "cache_hit") if cache_job is not None else _HEADERS
        for column in required:
            if column not in header:
                raise _error(path, header_line, column, f"missing required header. Add {column} to the export.")

        for line, cells in rows:
            if not any(cells):
                continue
            _check_encoding(path, line, cells, header)
            if len(cells) < len(header):
                raise _error(path, line, header[len(cells)], "missing field. Include a field for each header.")
            if len(cells) > len(header):
                raise _error(path, line, len(header) + 1, "unexpected field. Quote values containing commas.")
            row = dict(zip(header, cells))
            key = (row["run_id"], row["run_attempt"])
            for column, value in zip(("run_id", "run_attempt"), key):
                if _POSITIVE_INTEGER.fullmatch(value) is None:
                    raise _error(path, line, column, "enter a positive whole number without commas")
            name = row["job_name"]
            if name not in job_ids:
                raise _error(path, line, "job_name", f"job {name!r} is absent from the dependency map. Use the same graph version.")
            if "conclusion" in row and row["conclusion"].casefold() != "success":
                raise _error(path, line, "conclusion", "include only complete successful attempts. Remove this entire attempt.")
            attempt = attempts.setdefault(key, {})
            first_lines.setdefault(key, line)
            if name in attempt:
                raise _error(path, line, "job_name", f"repeated job {name!r}. Keep one row per job in each attempt.")
            workflow_name = row.get("workflow_name", "")
            if attempt and workflow_name != next(iter(attempt.values())).workflow_name:
                raise _error(path, line, "workflow_name", "use the same workflow name across this attempt")
            try:
                duration = _milliseconds(row["wall_seconds"])
            except ValueError as exc:
                raise _error(path, line, "wall_seconds", str(exc)) from exc
            start = _timestamp(path, line, "started_at_utc", row["started_at_utc"])
            finish = _timestamp(path, line, "completed_at_utc", row["completed_at_utc"])
            if finish < start:
                raise _error(path, line, "completed_at_utc", "enter a completion at or after this job's start")
            cache_hit = ""
            if name == cache_job:
                flag = row["cache_hit"].casefold()
                if flag not in _CACHE_LABELS:
                    raise _error(path, line, "cache_hit", "enter true or false (or 1 or 0). Leave unknown values blank.")
                cache_hit = _CACHE_LABELS[flag]
            attempt[name] = _Timing(start, finish, duration, cache_hit, workflow_name, row.get("run_url", ""))

    if not attempts:
        raise _error(path, header_line, "run_id", "add at least one complete attempt below the header")
    for (run_id, attempt), timings in attempts.items():
        missing = sorted(job_ids.keys() - timings.keys())
        if missing:
            raise _error(path, first_lines[(run_id, attempt)], "job_name",
                         f"run {run_id} attempt {attempt} is missing {len(missing)} job(s), including {missing[0]!r}. Export all jobs in the map.")
    return attempts


def compare_runs(path, needs_path, gate, scenarios, cache_job):
    job_ids, names, gate_jobs = _topology(needs_path, gate)
    for scenario in scenarios:
        for name in scenario.targets:
            if name not in job_ids:
                raise ValueError(f"{needs_path}: scenario {scenario.name!r} targets unknown job {name!r}. Use exact job names.")
    if cache_job is not None and cache_job not in job_ids:
        raise ValueError(f"{needs_path}: cache job {cache_job!r} is missing. Use an exact job name for --cache-job.")
    targets = [set(scenario.targets) for scenario in scenarios]
    runs = []
    for key, timings in _read_attempts(path, job_ids, cache_job).items():
        start = min(timing.start for timing in timings.values())
        finish = timings[gate].finish
        observed_ms = Fraction((finish - start) // timedelta(microseconds=1), 1000)
        workflows = [Workflow(tuple(
                Job(job.id, timings[names[job.id]].duration_ms, job.needs, names[job.id] in target_names)
                for job in gate_jobs
        )) for target_names in targets]
        baseline = Fraction(_scalar_makespan(workflows[0], Fraction(1)))
        projections = tuple(
            Fraction(_scalar_makespan(workflow, scenario.retained), scenario.retained.denominator)
            for workflow, scenario in zip(workflows, scenarios)
        )
        cache_hit = timings[cache_job].cache_hit if cache_job is not None else ""
        urls = {timing.run_url for timing in timings.values() if timing.run_url}
        run_url = next(iter(urls)) if len(urls) == 1 else ""
        runs.append(Run(key, timings[gate].workflow_name, start, finish, cache_hit, observed_ms, baseline,
                        projections, run_url))
    return runs


def _seconds_cell(milliseconds):
    whole, fraction = divmod(round(milliseconds * 1000), 1_000_000)
    return f"{whole}.{fraction:06d}".rstrip("0").rstrip(".")


def _utc(date):
    return date.isoformat().replace("+00:00", "Z")


def csv_text(runs, gate, scenarios, cache_job):
    def label(text):
        # Keep labels as text when a spreadsheet would read them as formulas.
        return "'" + text if text.lstrip().startswith(("=", "+", "-", "@")) else text

    optional = {
        "Run URL": any(run.run_url for run in runs),
        "Workflow name": any(run.workflow_name for run in runs),
        "Cache job": bool(cache_job),
        "Cache hit": any(run.cache_hit for run in runs),
    }
    indices = [index for index, name in enumerate(_CSV_COLUMNS) if optional.get(name, True)]
    output = StringIO(newline="")
    output.write("\ufeff")
    writer = csv.writer(output)
    writer.writerow([_CSV_COLUMNS[index] for index in indices])
    for run in runs:
        row = [*run.key, label(run.run_url), label(run.workflow_name), label(gate), _utc(run.first_start), _utc(run.gate_finish),
               label(cache_job or ""), run.cache_hit, _seconds_cell(run.observed), _seconds_cell(run.baseline)]
        for scenario, projected in zip(scenarios, run.projected):
            row.extend((label(scenario.name), _seconds_cell(projected), _seconds_cell(run.baseline - projected)))
        writer.writerow([row[index] for index in indices])
    return output.getvalue()


def _p90(values):
    return sorted(values)[(9 * len(values) + 9) // 10 - 1]


def summary(runs, gate, scenarios, cache_job, *, markdown):
    def label(text):
        single_line = " ".join(text.splitlines())
        return escape(single_line) if markdown else single_line

    def table_row(*cells):
        return "| " + " | ".join(str(cell).replace("|", r"\|") for cell in cells) + " |"

    def seconds(value):
        return format_seconds(value)[:-2]

    baseline = [run.baseline for run in runs]
    observed = [run.observed for run in runs]
    projected = list(zip(*(run.projected for run in runs)))
    savings = [[run.baseline - run.projected[i] for run in runs] for i in range(2)]
    baseline_p90 = _p90(baseline)
    p90s = [_p90(values) for values in projected]
    winner = p90s.index(min(p90s))
    best = p90s[winner]
    change = f"down {format_seconds(baseline_p90 - best)} from {format_seconds(baseline_p90)}"
    if p90s[0] == p90s[1]:
        conclusion = f"Both scenarios have a modeled P90 of {format_seconds(best)} for {label(gate)} ({change})."
    else:
        conclusion = f"Lower modeled P90 for {label(gate)}: {label(scenarios[winner].name)} at {format_seconds(best)} ({change})."
    last_finish = _utc(max(run.gate_finish for run in runs))
    first_start = _utc(min(run.first_start for run in runs))
    count = len(runs)
    unit = "attempt" if count == 1 else "attempts"
    scope = f"Compared {count:,} {unit} from {first_start} to {last_finish}."
    if not markdown:
        return f"{conclusion}\n{scope}"

    lines = [conclusion, "", scope, "",
             "Observed gate time runs from the first job start to the gate finish. It includes intervening waits.",
             "Modeled times use job durations and dependencies and assume no runner queue. "
             "All times and savings are in seconds. P50 is the median. P90 uses nearest rank.",
             ""]
    for scenario in scenarios:
        lines.append(f"- {label(scenario.name)} at {scenario.speedup}x: {', '.join(map(label, scenario.targets))}.")
    lines.extend(("", table_row("Gate time", "P50", "P90", "Median saving per attempt",
                                "P90 drop", "Attempts with no saving"), table_row(*(["---"] * 6)),
                  table_row("Observed gate time", seconds(median(observed)), seconds(_p90(observed)), "", "", ""),
                  table_row("Modeled baseline", seconds(median(baseline)), seconds(baseline_p90), "", "", "")))
    for scenario, values, saved, p90 in zip(scenarios, projected, savings, p90s):
        lines.append(table_row(label(scenario.name), seconds(median(values)), seconds(p90), seconds(median(saved)),
                               seconds(baseline_p90 - p90), saved.count(0)))

    if cache_job is not None:
        lines.extend(("", f"Median saving per attempt by recorded cache hit for {label(cache_job)}.", "",
                      table_row("Cache hit", "Attempts", *(label(scenario.name) for scenario in scenarios)),
                      table_row(*(["---"] * 4))))
        for flag in ("No", "Yes", "Unknown"):
            indices = [i for i, run in enumerate(runs) if run.cache_hit == flag]
            if indices:
                lines.append(table_row(flag, len(indices), *(seconds(median(saved[i] for i in indices)) for saved in savings)))
    return "\n".join(lines)
