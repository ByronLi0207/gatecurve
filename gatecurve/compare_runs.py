"""Compare two fixed speedups at the same gate across recorded CI attempts."""

import csv
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from fractions import Fraction
from html import escape
from io import StringIO
from statistics import median

from . import __version__
from .core import Job, Workflow, _DependencyCycle, _MAX_DURATION_MS, _scalar_makespan
from .csv_input import _check_encoding, _error, _export_rows, _milliseconds, _rows
from .formats import read_json
from .report import format_seconds
from .run_schedule import gate_time


_HEADERS = ("run_id", "run_attempt", "job_name", "started_at_utc", "completed_at_utc")
_WALL_TIME_ALIAS = "wall_time_(s)"
_CSV_COLUMNS = (
    "Run ID", "Run attempt", "Run URL", "Workflow name", "Gate job", "First job start (UTC)", "Gate finish (UTC)",
    "Cache hit", "Observed gate time (s)", "Modeled baseline (s)",
)
_POSITIVE_INTEGER = re.compile(r"[0-9]*[1-9][0-9]*")
_MONTH_FIRST_DATES = (
    "%m/%d/%Y %H:%M:%S", "%m/%d/%Y %H:%M", "%m/%d/%Y %I:%M:%S %p", "%m/%d/%Y %I:%M %p",
)
_DAY_FIRST_DATES = (
    "%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M", "%d/%m/%Y %I:%M:%S %p", "%d/%m/%Y %I:%M %p",
)
_YEAR_FIRST_DATES = ("%Y/%m/%d %H:%M:%S", "%Y/%m/%d %H:%M")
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


def read_needs(path):
    try:
        needs = read_json(path)
    except ValueError as exc:
        raise ValueError(f"{path}: {exc}. Check the JSON dependency map.") from exc
    limits = []
    if isinstance(needs, dict) and isinstance(needs.get("needs"), dict):
        jobs = needs["needs"]
        groups = needs.get("max_parallel")
        if set(needs) != {"needs", "max_parallel"} or not isinstance(groups, list):
            raise ValueError(f"{path}: use a needs object and a max_parallel array. Re-run prepare-runs to rebuild the file.")
        seen = set()
        for index, group in enumerate(groups, 1):
            if (not isinstance(group, dict) or set(group) != {"limit", "jobs"}
                    or type(group["limit"]) is not int or group["limit"] < 1
                    or not isinstance(group["jobs"], list) or not group["jobs"]
                    or any(not isinstance(name, str) for name in group["jobs"])):
                raise ValueError(f"{path}: max_parallel group {index} needs a positive limit and an array of job names. "
                                 "Re-run prepare-runs to rebuild the file.")
            for name in group["jobs"]:
                if name not in jobs or name in seen:
                    raise ValueError(f"{path}: max_parallel group {index} lists unknown or repeated job {name!r}. "
                                     "List each job from the dependency map in at most one group.")
                seen.add(name)
            limits.append((group["limit"], tuple(group["jobs"])))
        needs = jobs
    if not isinstance(needs, dict) or not needs:
        raise ValueError(f"{path}: enter a JSON object mapping each job name to an array of prerequisite job names")
    return needs, tuple(limits)


def _topology(path, needs, gate):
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
    return ids, names, workflow, tuple(job for job in workflow.jobs if job.id in required)


def _parallel_pools(path, job_ids, limits):
    pools = {}
    for pool, (limit, job_names) in enumerate(limits):
        if type(limit) is not int or limit < 1 or not job_names:
            raise ValueError("--max-parallel needs a positive whole number and at least one job name.")
        for name in job_names:
            if name not in job_ids:
                raise ValueError(f"{path}: --max-parallel job {name!r} is missing. Use an exact job name.")
            job = job_ids[name]
            if job in pools:
                raise ValueError(f"--max-parallel repeats job {name!r}. List each job in only one group.")
            pools[job] = pool
    return pools


def _timestamp(path, line, column, text, *, ambiguous_dates=None, day_first=False):
    value = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
    # Python 3.9 expects ISO fractional seconds with exactly 3 or 6 digits.
    value = re.sub(r"(?<=\d\d:\d\d:\d\d)\.(\d{1,6})(?!\d)", lambda match: "." + match[1].ljust(6, "0"), value)
    if len(value) >= 16 and value[10] in "T ":
        try:
            date = datetime.fromisoformat(value)
            return date.replace(tzinfo=timezone.utc) if date.tzinfo is None else date.astimezone(timezone.utc)
        except (ValueError, OverflowError):
            pass
    slash_dates = _DAY_FIRST_DATES if day_first else _MONTH_FIRST_DATES
    for pattern in (*slash_dates, *_YEAR_FIRST_DATES):
        try:
            date = datetime.strptime(text, pattern).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
        if (ambiguous_dates is not None and not ambiguous_dates and pattern.startswith("%m")
                and date.day <= 12 and date.day != date.month):
            ambiguous_dates.append((line, column))
        return date
    iso_hint = "use an ISO timestamp like 2026-12-01T14:30:00Z or a "
    if day_first:
        raise _error(path, line, column, iso_hint + "day-first UTC date and time (DD/MM/YYYY HH:MM:SS).")
    raise _error(path, line, column,
                 iso_hint + "month-first UTC date and time (MM/DD/YYYY HH:MM:SS). "
                 "Convert day-first spreadsheet dates (DD/MM/YYYY) to ISO before exporting.")


def _read_attempts(path, job_ids, cache_job, *, ambiguous_dates=None, runtime_from_timestamps=False, day_first=False):
    attempts = {}
    first_lines = {}
    with path.open(encoding="utf-8-sig", errors="surrogateescape", newline="") as stream:
        rows = _rows(stream, path)
        header_line, header = next(rows, (1, []))
        _check_encoding(path, header_line, header)
        header = ["_".join(cell.casefold().split()) for cell in header]
        field_count = len(header)
        while header and not header[-1]:
            header.pop()
        unnamed_tail = field_count - len(header)
        columns = set()
        for index, column in enumerate(header, 1):
            if not column:
                raise _error(path, header_line, index, "add a header name or delete this column")
            if column in columns:
                raise _error(path, header_line, index, f"duplicate header. Keep one {column!r} column.")
            columns.add(column)
        if "wall_seconds" not in columns and _WALL_TIME_ALIAS in columns:
            header[header.index(_WALL_TIME_ALIAS)] = "wall_seconds"
            columns.add("wall_seconds")
        derive_runtime = runtime_from_timestamps and "wall_seconds" not in columns
        required = _HEADERS if derive_runtime else (*_HEADERS, "wall_seconds")
        if cache_job is not None:
            required = (*required, "cache_hit")
        for column in required:
            if column not in columns:
                hint = (" Use --runtime-from-timestamps if start and completion measure job runtime."
                        if column == "wall_seconds" else "")
                raise _error(
                    path, header_line, column,
                    f"missing required header. Add or rename a column to {column!r}. "
                    f"Expected required headers are {', '.join(required)}.{hint}",
                )

        for line, row in _export_rows(path, rows, header, unnamed_tail=unnamed_tail):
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
            if not derive_runtime:
                runtime = row["wall_seconds"]
                if not runtime:
                    raise _error(
                        path, line, "wall_seconds",
                        "missing duration. Enter the recorded runtime in seconds. "
                        "Use completed_at_utc minus started_at_utc if those timestamps measure runtime, "
                        "or remove the whole attempt if runtime is unavailable.",
                    )
                try:
                    duration = _milliseconds(runtime)
                except ValueError as exc:
                    raise _error(path, line, "wall_seconds", str(exc)) from exc
            start = _timestamp(path, line, "started_at_utc", row["started_at_utc"],
                               ambiguous_dates=ambiguous_dates, day_first=day_first)
            finish = _timestamp(path, line, "completed_at_utc", row["completed_at_utc"],
                                ambiguous_dates=ambiguous_dates, day_first=day_first)
            if finish < start:
                raise _error(path, line, "completed_at_utc", "enter a completion at or after this job's start")
            if derive_runtime:
                duration, remainder = divmod(finish - start, timedelta(milliseconds=1))
                if remainder or duration > _MAX_DURATION_MS:
                    raise _error(path, line, "completed_at_utc", "use timestamps that give a runtime in whole "
                                 f"milliseconds, up to {_MAX_DURATION_MS // 1000:,} seconds.")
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


def compare_runs(path, needs_path, gate, scenarios, cache_job, *, parallel_limits=None, definition=None,
                 ambiguous_dates=None, runtime_from_timestamps=False, day_first=False):
    needs, inferred_limits = read_needs(needs_path) if definition is None else definition
    if parallel_limits is None:
        parallel_limits = inferred_limits
    return _compare_attempts(None, needs_path, needs, gate, scenarios, cache_job, parallel_limits, csv_path=path,
                             ambiguous_dates=ambiguous_dates, runtime_from_timestamps=runtime_from_timestamps,
                             day_first=day_first)


def compare_attempts(attempts, needs_path, needs, gate, scenarios, cache_job, *, parallel_limits=()):
    return _compare_attempts(attempts, needs_path, needs, gate, scenarios, cache_job, parallel_limits)


def _compare_attempts(attempts, needs_path, needs, gate, scenarios, cache_job, parallel_limits, *, csv_path=None,
                      ambiguous_dates=None, runtime_from_timestamps=False, day_first=False):
    job_ids, names, topology, gate_jobs = _topology(needs_path, needs, gate)
    pools = _parallel_pools(needs_path, job_ids, parallel_limits)
    limits = [limit for limit, _ in parallel_limits]
    for scenario in scenarios:
        for name in scenario.targets:
            if name not in job_ids:
                raise ValueError(f"{needs_path}: scenario {scenario.name!r} targets unknown job {name!r}. Use exact job names.")
    if cache_job is not None and cache_job not in job_ids:
        raise ValueError(f"{needs_path}: cache job {cache_job!r} is missing. Use an exact job name for --cache-job.")
    if csv_path is not None:
        attempts = _read_attempts(csv_path, job_ids, cache_job, ambiguous_dates=ambiguous_dates,
                                  runtime_from_timestamps=runtime_from_timestamps, day_first=day_first)
    targets = [set(scenario.targets) for scenario in scenarios]
    runs = []
    for key, timings in attempts.items():
        start = min(timing.start for timing in timings.values())
        finish = timings[gate].finish
        observed_ms = Fraction((finish - start) // timedelta(microseconds=1), 1000)
        if limits:
            duration_ms = {job_ids[name]: timing.duration_ms for name, timing in timings.items()}
            start_order = {job_ids[name]: (timing.start, name) for name, timing in timings.items()}
            baseline = Fraction(gate_time(topology, job_ids[gate], duration_ms, start_order, pools, limits))
            projected_times = []
            for scenario, target_names in zip(scenarios, targets):
                retained = scenario.retained
                durations = {
                    job: duration * (retained.numerator if names[job] in target_names else retained.denominator)
                    for job, duration in duration_ms.items()
                }
                finish_ms = gate_time(topology, job_ids[gate], durations, start_order, pools, limits)
                projected_times.append(Fraction(finish_ms, retained.denominator))
            projections = tuple(projected_times)
        else:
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


def csv_text(runs, gate, scenarios, *, limited=False):
    def label(text):
        # Keep labels as text when a spreadsheet would read them as formulas.
        return "'" + text if text.lstrip().startswith(("=", "+", "-", "@")) else text

    optional = {
        "Run URL": any(run.run_url for run in runs),
        "Workflow name": any(run.workflow_name for run in runs),
        "Cache hit": any(run.cache_hit for run in runs),
    }
    output = StringIO(newline="")
    output.write("\ufeff")
    writer = csv.writer(output)
    if limited:
        columns = ["Run ID", "Run attempt", "Run URL", "Cache hit", "Lower gate time",
                   "Observed gate time (s)", "Modeled baseline (s)"]
        columns.extend(f"Scenario {scenario.name} gate time (s)" for scenario in scenarios)
        indices = [index for index, name in enumerate(columns) if optional.get(name, True)]
        writer.writerow([columns[index] for index in indices])
        for run in runs:
            first, second = run.projected
            choice = "Tie" if first == second else label(scenarios[int(second < first)].name)
            row = [*run.key, label(run.run_url), run.cache_hit, choice,
                   _seconds_cell(run.observed), _seconds_cell(run.baseline), *map(_seconds_cell, run.projected)]
            writer.writerow([row[index] for index in indices])
        return output.getvalue()

    columns = list(_CSV_COLUMNS)
    for scenario in scenarios:
        columns.extend((f"Scenario {scenario.name} gate time (s)", f"Scenario {scenario.name} saving (s)"))
    indices = [index for index, name in enumerate(columns) if optional.get(name, True)]
    writer.writerow([columns[index] for index in indices])
    for run in runs:
        row = [*run.key, label(run.run_url), label(run.workflow_name), label(gate), _utc(run.first_start), _utc(run.gate_finish),
               run.cache_hit, _seconds_cell(run.observed), _seconds_cell(run.baseline)]
        for projected in run.projected:
            row.extend((_seconds_cell(projected), _seconds_cell(run.baseline - projected)))
        writer.writerow([row[index] for index in indices])
    return output.getvalue()


def _p90(values):
    return sorted(values)[(9 * len(values) + 9) // 10 - 1]


def summary(runs, gate, scenarios, cache_job, *, markdown, parallel_limits=(), inputs=(), date_note=""):
    def label(text):
        single_line = " ".join(text.splitlines())
        return escape(single_line) if markdown else single_line

    def table_row(*cells):
        return "| " + " | ".join(str(cell).replace("|", r"\|") for cell in cells) + " |"

    def seconds(value):
        return ("-" if value < 0 else "") + format_seconds(abs(value))[:-2]

    baseline = [run.baseline for run in runs]
    observed = [run.observed for run in runs]
    projected = list(zip(*(run.projected for run in runs)))
    savings = [[run.baseline - run.projected[i] for run in runs] for i in range(2)]
    baseline_p90 = _p90(baseline)
    p90s = [_p90(values) for values in projected]
    winner = p90s.index(min(p90s))
    best = p90s[winner]
    change = f"down {format_seconds(baseline_p90 - best)} from {format_seconds(baseline_p90)}"
    if parallel_limits and best >= baseline_p90:
        conclusion = (f"Neither scenario lowers the modeled P90 for {label(gate)} "
                      f"(baseline {format_seconds(baseline_p90)}, best scenario {format_seconds(best)}).")
    elif p90s[0] == p90s[1]:
        conclusion = f"Both scenarios have a modeled P90 of {format_seconds(best)} for {label(gate)} ({change})."
    else:
        conclusion = f"Lower modeled P90 for {label(gate)}: {label(scenarios[winner].name)} at {format_seconds(best)} ({change})."
    last_finish = _utc(max(run.gate_finish for run in runs))
    first_start = _utc(min(run.first_start for run in runs))
    count = len(runs)
    unit = "attempt" if count == 1 else "attempts"
    scope = f"Compared {count:,} {unit} from {first_start} to {last_finish}."
    if not markdown and not parallel_limits:
        return f"{conclusion}\n{scope}"

    lines = [conclusion, "", scope, ""]
    if date_note:
        lines.extend((f"> {date_note}", ""))
    lines.append("Observed gate time runs from the first job start to the gate finish. It includes intervening waits.")
    if parallel_limits:
        source_names = ", ".join(label(path.name) for path in inputs)
        lines.extend((
            f"Inputs: {source_names}. Gatecurve {__version__}. All times are in seconds. P90 uses nearest rank.",
            "Jobs start when dependencies and a slot in their own group are ready. "
            "Ready jobs in a group take slots by recorded start time, then by job name. "
            "Slots free at the same time are counted together. Jobs outside these groups have unlimited slots.",
            "",
        ))
        for limit, job_names in parallel_limits:
            lines.append(f"- At most {limit} in parallel: {', '.join(map(label, job_names))}.")
    else:
        lines.append("Modeled times use job durations and dependencies and assume no runner queue. "
                     "All times and savings are in seconds. P50 is the median. P90 uses nearest rank.")
    lines.append("")
    for scenario in scenarios:
        lines.append(f"- {label(scenario.name)} at {scenario.speedup}x: {', '.join(map(label, scenario.targets))}.")
    if not markdown:
        lines.extend(("", f"Observed P90: {format_seconds(_p90(observed))}.",
                      f"Modeled baseline P90: {format_seconds(baseline_p90)}."))
        for scenario, p90 in zip(scenarios, p90s):
            lines.append(f"{label(scenario.name)} P90: {format_seconds(p90)}.")
        return "\n".join(lines)
    if parallel_limits:
        lines.extend(("", table_row("Gate time", "P90", "P90 drop"), table_row("---", "---", "---"),
                      table_row("Observed gate time", seconds(_p90(observed)), ""),
                      table_row("Modeled baseline", seconds(baseline_p90), "")))
        for scenario, p90 in zip(scenarios, p90s):
            lines.append(table_row(label(scenario.name), seconds(p90), seconds(baseline_p90 - p90)))
    else:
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
