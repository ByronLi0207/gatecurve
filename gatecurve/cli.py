"""Command-line entry points."""

import argparse
import os
import re
import sys
from decimal import Decimal
from fractions import Fraction
from io import TextIOWrapper
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Union

from . import __version__
from .actions import draft_plan, import_actions_with_provenance
from .actions_capture import capture_public_attempt, read_workflow_yaml
from .actions_topology import infer_draft_plan
from .collect_runs import collect_runs
from .compare_runs import Scenario, compare_runs, csv_text, read_needs, summary as run_summary
from .core import Workflow, sweep, verify
from .csv_input import read_workflow_csv
from .demo import demo_workflow
from .formats import (
    actions_provenance_data,
    certificate_data,
    json_text,
    parse_actions_provenance,
    parse_workflow,
    read_json,
    verify_certificate,
    workflow_data,
)
from .gitlab import read_gitlab_jobs
from .prepare_runs import prepare_runs
from .publication import (
    ACTIONS_IMPORT,
    ANALYSIS,
    CURRENT,
    check_destinations,
    check_report_generation,
    current_generation,
    publish,
    replace_outputs,
)
from .report import format_seconds, make_html


def _write(path: Path, content: str, *, overwrite: bool = True) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(
        dir=path.parent, prefix=".gatecurve-", delete=False, mode="w", encoding="utf-8", newline="\n"
    ) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(content)
            stream.close()
            if overwrite:
                os.replace(temporary, path)
            else:
                try:
                    os.link(temporary, path)
                except FileExistsError as exc:
                    raise ValueError(f"{path} already exists. Use --force to replace the plan.") from exc
        finally:
            temporary.unlink(missing_ok=True)


def _speedup_factor(value: str) -> Union[Decimal, Fraction]:
    factor = None
    if re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", value):
        factor = Decimal(value)
    elif re.fullmatch(r"[0-9]+/[0-9]*[1-9][0-9]*", value):
        factor = Fraction(value)
    if factor is not None and factor >= 1:
        return factor
    raise argparse.ArgumentTypeError("enter a decimal or ratio of at least 1, such as 1.25 or 5/4")


class _StoreOnce(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest) is not None:
            raise argparse.ArgumentError(self, "use this option only once")
        setattr(namespace, self.dest, values)


def _comparison_options(arguments):
    if len(arguments.scenario) != 2:
        raise ValueError("give exactly two --scenario NAME SPEEDUP JOB [JOB ...] options")
    scenarios = []
    for fields in arguments.scenario:
        if len(fields) < 3 or not fields[0].strip():
            raise ValueError("each --scenario needs a name, a speedup, and at least one target job")
        name, speedup, *jobs = fields
        if len(set(jobs)) != len(jobs):
            raise ValueError(f"--scenario {name!r} repeats a target. List each target job once.")
        try:
            retained = 1 / Fraction(_speedup_factor(speedup))
        except (argparse.ArgumentTypeError, ValueError) as exc:
            raise ValueError(f"--scenario {name!r}: {exc}") from exc
        scenarios.append(Scenario(name.strip(), speedup, retained, tuple(jobs)))
    if scenarios[0].name.casefold() == scenarios[1].name.casefold():
        raise ValueError("give the two scenarios different names")

    limits = []
    for count, *jobs in arguments.max_parallel:
        if not jobs or not re.fullmatch(r"[0-9]+", count) or int(count) < 1:
            raise ValueError("--max-parallel needs a positive whole number and at least one job name. Use N JOB [JOB ...].")
        limits.append((int(count), jobs))
    return scenarios, limits


def _compare_runs(arguments):
    scenarios, limits = _comparison_options(arguments)
    output = arguments.output
    inputs = [arguments.jobs, arguments.needs]
    check_destinations([output], inputs)
    gate = arguments.finish_at
    cache_job = arguments.cache_job
    definition = read_needs(arguments.needs)
    limits = limits or definition[1]
    ambiguous_dates = []
    runs = compare_runs(*inputs, gate, scenarios, cache_job, parallel_limits=limits, definition=definition,
                        ambiguous_dates=ambiguous_dates, runtime_from_timestamps=arguments.runtime_from_timestamps,
                        day_first=arguments.day_first)
    markdown = arguments.format == "markdown"
    date_note = ""
    if ambiguous_dates:
        date_note = ("Ambiguous slash dates were read month first (MM/DD/YYYY). "
                     "For a day-first export (DD/MM/YYYY), convert both timestamp columns to ISO and rerun.")
        line, column = ambiguous_dates[0]
        print(f"gatecurve: warning: {arguments.jobs}: line {line}, column {column!r}: {date_note}", file=sys.stderr)
    summary = run_summary(runs, gate, scenarios, cache_job, markdown=markdown, parallel_limits=limits,
                          inputs=inputs, date_note=date_note if markdown else "")
    _write(output, csv_text(runs, gate, scenarios, limited=bool(limits)))
    saved = f"Saved run comparison: {output}"
    if markdown:
        print(summary, flush=True)
        print(saved, file=sys.stderr)
    else:
        conclusion, scope = summary.split("\n", 1)
        print(conclusion)
        print(saved)
        print(scope.lstrip("\n"))


def _compare_monthly(arguments):
    from .monthly_runs import compare_monthly

    scenarios, limits = _comparison_options(arguments)
    output = arguments.output
    markdown = arguments.format == "markdown"
    runs_path = arguments.runs
    selection = None
    inputs = [runs_path]
    if arguments.cache is not None:
        inputs.append(arguments.cache)
    selection_options = ("repository", "workflow", "from_date", "through_date")
    if arguments.attempt_details is not None:
        missing = [f"--{name.replace('_', '-')}" for name in selection_options if getattr(arguments, name) is None]
        if missing:
            raise ValueError(f"Supply {', '.join(missing)} with --attempt-details to select the monthly attempts.")
        inputs.append(arguments.attempt_details)
        check_destinations([output], inputs)
        selection = collect_runs(
            runs_path, arguments.attempt_details, arguments.repository, arguments.workflow,
            arguments.from_date, arguments.through_date,
        )
        if not selection.records:
            raise ValueError(
                "No successful complete attempts match the monthly selection. "
                "Check the workflow ID and dates or export complete attempts.\n\n" + selection.summary(markdown=markdown)
            )
        runs_path = arguments.attempt_details
    elif any(getattr(arguments, name) is not None for name in selection_options):
        raise ValueError("Add --attempt-details and pass the saved run list as the first argument to select attempts.")
    other_attempts = {(str(run), str(attempt)) for run, attempt, _ in selection.excluded} if selection else set()
    result = compare_monthly(
        runs_path, arguments.workflows, arguments.workflow_file, arguments.finish_at,
        scenarios, arguments.cache, arguments.cache_job, parallel_limits=limits, git_worktree=arguments.git_worktree,
        records=selection.records if selection else None, other_attempts=other_attempts,
    )
    check_destinations([output], (*inputs, *result.inputs))
    summary = result.summary(markdown=markdown, selection=selection)
    _write(output, result.csv_text(include_timestamps=arguments.include_timestamps))
    saved = f"Saved monthly comparison: {output}"
    if markdown:
        print(summary, flush=True)
        print(saved, file=sys.stderr)
    else:
        conclusion, _, details = summary.partition("\n")
        print(conclusion)
        print(saved)
        if details.strip():
            print(details.lstrip("\n"))


def _collect_runs(arguments):
    inputs = [arguments.list, arguments.details]
    output = arguments.output
    check_destinations([output], inputs)
    result = collect_runs(*inputs, arguments.repository, arguments.workflow, arguments.from_date, arguments.through_date)
    markdown = arguments.format == "markdown"
    summary = result.summary(markdown=markdown)
    _write(output, result.jsonl)
    saved = f"Saved run export: {output}"
    if markdown:
        print(summary, flush=True)
        print(saved, file=sys.stderr)
    else:
        conclusion, _, details = summary.partition("\n")
        print(conclusion)
        print(saved)
        if details.strip():
            print(details.lstrip("\n"))


def _prepare_runs(arguments):
    jobs = arguments.output_dir / "jobs.csv"
    dependencies = arguments.output_dir / "release-needs.json"
    inputs = [arguments.runs, arguments.workflow]
    if arguments.cache is not None:
        inputs.append(arguments.cache)
    check_destinations([jobs, dependencies], inputs)
    parallel_limit_warnings = []
    jobs_csv, needs, attempts, row_count = prepare_runs(
        arguments.runs, arguments.workflow, arguments.cache, head_sha=arguments.head_sha,
        parallel_limit_warnings=parallel_limit_warnings,
    )
    replace_outputs({jobs: jobs_csv, dependencies: json_text(needs)}, inputs)
    for warning in parallel_limit_warnings:
        print(f"gatecurve: warning: {arguments.workflow}: {warning}", file=sys.stderr)
    print(f"Prepared {row_count} job rows from {attempts} run attempts. Review the draft dependencies before comparing runs.")
    print(f"Saved jobs: {jobs}")
    print(f"Saved draft dependencies: {dependencies}")
    names = ", ".join(path.name for path in inputs)
    print(f"Inputs: {names}. Gatecurve {__version__}. Timestamps are UTC. Durations are in seconds.")


def _read_workflow(path: Path, *, decimal_comma=False, selected_columns=None) -> Workflow:
    if path.suffix.casefold() == ".csv":
        return read_workflow_csv(path, selected_columns=selected_columns, decimal_comma=decimal_comma)
    if decimal_comma:
        raise ValueError("--decimal-comma-csv requires a .csv timing file")
    try:
        return parse_workflow(read_json(path))
    except ValueError as exc:
        raise ValueError(f"{path}: {exc}") from exc


def _finish_at_workflow(workflow: Workflow, job_id: str, source: Path) -> Workflow:
    jobs = {job.id: job for job in workflow.jobs}
    if job_id not in jobs:
        raise ValueError(f"{source}: --finish-at job ID {job_id!r} was not found. Use an exact job ID from the input.")
    included = {job_id}
    pending = [job_id]
    while pending:
        for need in jobs[pending.pop()].needs:
            if need not in included:
                included.add(need)
                pending.append(need)
    return Workflow(tuple(job for job in workflow.jobs if job.id in included))


def _summary_lines(
    workflow, segments, *, report_path, provenance=None, markdown=False, details=False,
    factor=None, finish_at=None,
):
    """Describe the curve in words: the time now, each switch of bottleneck, and the floor."""
    labels = provenance.get("job_labels", {}) if provenance else {}

    def job_label(job_id):
        label = " ".join(labels.get(job_id, job_id).splitlines())
        if not markdown:
            return label
        delimiter = "`" * (1 + max(map(len, re.findall(r"`+", label)), default=0))
        if label.startswith("`") or label.endswith("`"):
            label = f" {label} "
        return f"{delimiter}{label}{delimiter}"

    def chain(segment):
        return " > ".join(job_label(job_id) for job_id in segment.path)

    def speedup(factor):
        if details or factor.denominator == 1:
            return f"{factor}x"
        hundredths = round(factor * 100)
        if hundredths == 100:
            return "<1.01x"
        label = f"{hundredths // 100}.{hundredths % 100:02d}x"
        return label if factor * 100 == hundredths else f"about {label}"

    def duration(milliseconds):
        exact = Fraction(milliseconds)
        if exact.denominator == 1:
            return format_seconds(exact)
        if details:
            return f"{exact / 1000} s"
        return "under 0.001 s" if exact < 1 else f"about {format_seconds(exact)}"

    current = segments[-1]
    baseline = current.fixed_ms + current.targeted_ms
    targets = [job_label(job.id) for job in workflow.jobs if job.target]
    gate = job_label(finish_at) if finish_at is not None else None
    lines = []
    if factor is not None:
        retained = 1 / Fraction(factor)
        # At a switch, select the path that stays critical with further speedup.
        scenario = next(segment for segment in segments if segment.lo <= retained <= segment.hi)
        estimate = scenario.fixed_ms + retained * scenario.targeted_ms
        destination = f" to {gate}" if gate is not None else ""
        lines.append(
            f"At {factor}x speedup: {duration(estimate)}{destination}, "
            f"saving {duration(baseline - estimate)}. Limited by: {chain(scenario)}"
        )
        if markdown:
            lines.append("")
    modeled = f"Modeled time to {gate}" if gate is not None else "Modeled pipeline time"
    lines.append(f"{modeled}: {duration(baseline)}. Limited by: {chain(current)}")
    if provenance is not None and "observed_span_ms" in provenance:
        if markdown:
            lines.append("")
        lines.append(f"Observed job span: {duration(provenance['observed_span_ms'])} (first job start to last job finish).")
    if not markdown:
        lines.append(f"Open report: {report_path}")
    lines.append("")
    lines.append(f"Target jobs: {', '.join(targets) if targets else 'none'}")
    if not details and (factor is not None or finish_at is not None):
        return lines

    switches = [(upper.lo, upper, lower) for lower, upper in zip(segments, segments[1:])]
    if switches:
        switches.reverse()
        rows = [
            (speedup(1 / x), duration(upper.fixed_ms + x * upper.targeted_ms), chain(lower))
            for x, upper, lower in switches
        ]
        time_label = "Gate time" if gate is not None else "Pipeline time"
        header = ("Speedup of target jobs", time_label, "Then limited by")
        lines.append("")
        if markdown:
            for row in (header, ("---", "---", "---"), *rows):
                lines.append("| " + " | ".join(cell.replace("|", r"\|") for cell in row) + " |")
        else:
            widths = [max(len(header[i]), *(len(row[i]) for row in rows)) for i in range(2)]
            lines.append("  ".join((header[0].ljust(widths[0]), header[1].ljust(widths[1]), header[2])))
            lines.extend("  ".join((row[0].ljust(widths[0]), row[1].ljust(widths[1]), row[2])) for row in rows)
        if len({row[0] for row in rows}) < len(rows):
            lines.extend(("", "Some switches round to the same speedup. Use --details for exact values."))
    lines.append("")
    floor = format_seconds(segments[0].fixed_ms)
    subject = "gate time" if gate is not None else "pipeline"
    if segments[0].targeted_ms == 0 and len(segments) > 1:
        floor_factor = 1 / segments[0].hi
        if not details and (floor_factor * 100).denominator != 1:
            lines.append(
                f"Beyond the last switch, the {subject} stays at {floor}. Use --details for the exact speedup."
            )
        else:
            lines.append(f"Beyond that the target jobs no longer matter: the {subject} stays at {floor}.")
    elif segments[0].targeted_ms == 0:
        lines.append(f"The {subject} stays at {floor} at every speedup.")
    else:
        lines.append(f"With unlimited speedup the {subject} approaches {floor}.")
    return lines


def _generate(
    workflow, output: Path, title: str, input_paths=(), *, provenance=None, markdown=False, details=False,
    factor=None, finish_at=None,
):
    segments = sweep(workflow)
    verify(workflow, segments)
    baseline = segments[-1].fixed_ms + segments[-1].targeted_ms
    observed = (provenance or {}).get("observed_span_ms")
    if observed is not None and Fraction(observed) < baseline:
        raise ValueError("the observed span is below the modeled baseline")
    if finish_at is not None:
        label = (provenance or {}).get("job_labels", {}).get(finish_at, finish_at)
        title = f"{title} to {' '.join(label.splitlines())}"
    report_path = output / "report.html"
    report = make_html(workflow, segments, title, provenance=provenance, speedup=factor)
    if details:
        artifacts = {
            "certificate.json": json_text(certificate_data(workflow, segments)),
            "report.html": report,
            "workflow.json": json_text(workflow_data(workflow)),
        }
        generation = publish(output, artifacts, input_paths, kind=ANALYSIS)
    else:
        check_destinations([report_path], input_paths)
        _write(report_path, report)

    for line in _summary_lines(
        workflow, segments, provenance=provenance, report_path=report_path, markdown=markdown, details=details,
        factor=factor, finish_at=finish_at,
    ):
        print(line)
    if details:
        stream = sys.stderr if markdown else sys.stdout
        print(f"\nSaved workflow: {generation / 'workflow.json'}", file=stream)
        print(f"Saved certificate: {generation / 'certificate.json'}", file=stream)


def _add_comparison_options(parser):
    parser.add_argument("--finish-at", metavar="JOB", required=True, action=_StoreOnce, help="job that marks the gate finish")
    parser.add_argument(
        "--scenario", metavar="VALUE", nargs="+", action="append", required=True,
        help="give NAME SPEEDUP JOB [JOB ...] twice, once for each scenario",
    )
    parser.add_argument("--cache-job", metavar="JOB", action=_StoreOnce, help="include the recorded cache hit for this job")
    parser.add_argument(
        "--max-parallel", metavar="VALUE", nargs="+", action="append", default=[],
        help="replace saved slot limits with N JOB [JOB ...] for each limited group",
    )
    parser.add_argument("--output", type=Path, required=True, help="write the per-attempt CSV here")
    parser.add_argument("--format", choices=("text", "markdown"), default="text", help="standard output summary format")


def _parser():
    parser = argparse.ArgumentParser(
        prog="gatecurve",
        description="Estimate how much sooner CI finishes when selected jobs get faster.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)

    demo = commands.add_parser("demo", help="reproduce the bundled synthetic CI example")
    demo.add_argument("--output-dir", type=Path, default=Path("build/demo"))
    demo.add_argument("--details", action="store_true", help="show exact ratios and save a verifiable snapshot")

    analyze = commands.add_parser("analyze", help="summarize expected savings and write an HTML report")
    analyze.add_argument("workflow", type=Path, help="workflow JSON or job timing CSV")
    analyze.add_argument("--output-dir", type=Path, default=Path("build/report"))
    analyze.add_argument("--title", default="Workflow speedup")
    analyze.add_argument(
        "--provenance", type=Path, help="read job names and the observed job span from an Actions sidecar",
    )
    analyze.add_argument("--format", choices=("text", "markdown"), default="text", help="standard output summary format")
    analyze.add_argument(
        "--speedup", metavar="X", type=_speedup_factor, action=_StoreOnce,
        help="estimate a decimal or ratio target speedup of at least 1",
    )
    analyze.add_argument(
        "--finish-at", metavar="JOB", action=_StoreOnce, help="model completion of this job and its prerequisites",
    )
    analyze.add_argument(
        "--decimal-comma-csv", action="store_true", help="read a semicolon-delimited timing CSV with decimal commas",
    )
    analyze.add_argument("--details", action="store_true", help="show exact ratios and save a verifiable snapshot")

    compare = commands.add_parser("compare-runs", help="compare two speedups across CI run attempts")
    compare.add_argument("jobs", type=Path, help="CSV export with one row per job in each attempt")
    compare.add_argument("--needs", type=Path, required=True, help="JSON dependencies and any saved matrix limits")
    compare.add_argument("--runtime-from-timestamps", action="store_true",
                         help="use completion minus start as runtime when the CSV has no runtime column")
    compare.add_argument("--day-first", action="store_true",
                         help="read slash dates with the year last as DD/MM/YYYY UTC")
    _add_comparison_options(compare)

    monthly = commands.add_parser("compare-monthly", help="compare speedups across commits with matching workflow settings")
    monthly.add_argument("runs", type=Path, help="JSONL with successful attempts, or a saved run list with --attempt-details")
    workflows = monthly.add_mutually_exclusive_group(required=True)
    workflows.add_argument("--workflows", type=Path, metavar="DIR", help="directory with one subdirectory per commit SHA")
    workflows.add_argument("--git-worktree", type=Path, metavar="DIR", help="local Git worktree with the saved run commits")
    monthly.add_argument("--workflow-file", type=Path, required=True, metavar="PATH",
                         help="workflow YAML path within the Git repository or each SHA directory")
    monthly.add_argument("--attempt-details", type=Path, metavar="JSONL", help="saved gh run view details to match to the run list")
    monthly.add_argument("--repository", metavar="OWNER/REPO", help="repository from the saved run list")
    monthly.add_argument("--workflow", type=int, metavar="ID", help="numeric workflow ID from the saved run list")
    monthly.add_argument("--from-date", metavar="DATE", help="first run creation date in UTC")
    monthly.add_argument("--through-date", metavar="DATE", help="last run creation date in UTC")
    monthly.add_argument("--cache", type=Path, help="optional CSV of recorded cache hits by run ID, attempt, and job name")
    monthly.add_argument(
        "--include-timestamps", action="store_true", help="include the first job start and gate finish in the output CSV",
    )
    _add_comparison_options(monthly)

    prepare = commands.add_parser("prepare-runs", help="prepare a job CSV and draft dependencies from local Actions exports")
    prepare.add_argument("runs", type=Path, help="JSONL with one gh run view result per attempt")
    prepare.add_argument("--workflow", type=Path, required=True, help="Actions workflow YAML for these attempts")
    prepare.add_argument("--cache", type=Path, help="optional CSV of recorded cache hits by run ID, attempt, and job name")
    prepare.add_argument("--head-sha", metavar="SHA", help="prepare only attempts from this run commit")
    prepare.add_argument("--output-dir", type=Path, required=True, help="write jobs.csv and release-needs.json here")

    collect = commands.add_parser("collect-runs", help="group local Actions exports by run commit")
    collect.add_argument("list", type=Path, help="JSONL list of workflow runs saved with gh run list")
    collect.add_argument("details", type=Path, help="JSONL attempt details saved with gh run view")
    collect.add_argument("--repository", required=True, metavar="OWNER/REPO", help="repository from the export")
    collect.add_argument("--workflow", type=int, required=True, metavar="ID", help="numeric workflow ID from the export")
    collect.add_argument("--from-date", required=True, metavar="DATE", help="first run creation date in UTC")
    collect.add_argument("--through-date", required=True, metavar="DATE", help="last run creation date in UTC")
    collect.add_argument("--output", type=Path, required=True, help="write one JSONL grouped by run commit")
    collect.add_argument("--format", choices=("text", "markdown"), default="text", help="standard output summary format")

    draft = commands.add_parser("draft-actions-plan", help="draft job names and IDs from an archived attempt")
    draft.add_argument("jobs", type=Path)
    draft.add_argument("--output", type=Path, required=True)
    draft.add_argument("--workflow", type=Path, help="optional commit-pinned Actions workflow YAML")
    draft.add_argument("--force", action="store_true", help="replace an existing draft or plan")
    capture = commands.add_parser("capture-actions-plan", help="capture a public attempt and suggest dependencies")
    capture.add_argument("repository")
    capture.add_argument("run_id", type=int)
    capture.add_argument("attempt", type=int)
    capture.add_argument("--output-dir", type=Path, required=True)

    importer = commands.add_parser("import-actions", help="convert archived GitHub Actions job timing")
    importer.add_argument("plan", type=Path)
    importer.add_argument("jobs", type=Path)
    output = importer.add_mutually_exclusive_group(required=True)
    output.add_argument("--output", type=Path, help="write a workflow JSON file")
    output.add_argument("--output-dir", type=Path, help="publish a snapshot with both workflow and provenance")
    importer.add_argument("--provenance-output", type=Path, help="optional timing sidecar when using --output")

    gitlab = commands.add_parser("import-gitlab", help="convert GitLab jobs from a stage-ordered pipeline")
    gitlab.add_argument("jobs", type=Path, help="saved Jobs API JSON array or job timing CSV")
    gitlab.add_argument("--target", metavar="JOB", action="append", default=[], help="exact job name, repeatable")
    gitlab.add_argument("--output", type=Path, required=True, help="write a workflow JSON file")

    check = commands.add_parser("verify", help="check a certificate against its input workflow")
    check.add_argument("workflow", type=Path, nargs="?", help="workflow JSON or original job timing CSV")
    check.add_argument("certificate", type=Path, nargs="?")
    check.add_argument("--output-dir", type=Path, help="verify the latest calculation saved with --details")
    check.add_argument("--check-report", action="store_true", help="also check report.html against that saved calculation")
    check.add_argument(
        "--finish-at", metavar="JOB", action=_StoreOnce, help="use the original analysis gate with an input workflow",
    )
    check.add_argument(
        "--decimal-comma-csv", action="store_true", help="read a semicolon-delimited timing CSV with decimal commas",
    )
    return parser


def main(argv=None) -> int:
    if argv is None and isinstance(sys.stdout, TextIOWrapper) and sys.stdout.errors == "strict":
        # Escape unrepresentable text without changing the console or pipe encoding.
        sys.stdout.reconfigure(errors="backslashreplace")
    arguments = _parser().parse_args(argv)
    try:
        if arguments.command == "demo":
            _generate(demo_workflow(), arguments.output_dir, "Release pipeline", details=arguments.details)
        elif arguments.command == "compare-runs":
            _compare_runs(arguments)
        elif arguments.command == "compare-monthly":
            _compare_monthly(arguments)
        elif arguments.command == "prepare-runs":
            _prepare_runs(arguments)
        elif arguments.command == "collect-runs":
            _collect_runs(arguments)
        elif arguments.command == "capture-actions-plan":
            output = arguments.output_dir
            draft_path = output / "plan.json"
            if draft_path.exists() or draft_path.is_symlink():
                raise ValueError(f"{draft_path} already exists. Use a new output directory or draft-actions-plan --force.")
            yaml_data, archive, source = capture_public_attempt(
                arguments.repository, arguments.run_id, arguments.attempt, output
            )
            plan, warnings = infer_draft_plan(read_workflow_yaml(yaml_data), archive)
            evidence = {
                "capture.json": json_text(archive),
                "source.json": json_text(source),
                "workflow.yml": yaml_data.decode("utf-8"),
            }
            for name, content in evidence.items():
                path = output / name
                check_destinations([path], [])
                if path.exists():
                    if path.read_bytes() != content.encode("utf-8"):
                        raise ValueError(f"{path} belongs to a different capture. Use a new output directory.")
                    continue
                _write(path, content, overwrite=False)
            _write(draft_path, json_text(plan), overwrite=False)
            print(f"Captured {len(plan['jobs'])} jobs. Review the plan at {draft_path}.")
            for warning in warnings:
                print(f"gatecurve: unresolved: {warning}", file=sys.stderr)
        elif arguments.command == "draft-actions-plan":
            inputs = [arguments.jobs]
            if arguments.workflow is not None:
                inputs.append(arguments.workflow)
            check_destinations([arguments.output], inputs)
            archive = read_json(arguments.jobs)
            if arguments.workflow is None:
                plan, warnings = draft_plan(archive), ()
            else:
                plan, warnings = infer_draft_plan(read_workflow_yaml(arguments.workflow.read_bytes()), archive)
            _write(arguments.output, json_text(plan), overwrite=arguments.force)
            print(f"Drafted {len(plan['jobs'])} jobs to {arguments.output}. Review needs and target, then set reviewed to true.")
            for warning in warnings:
                print(f"gatecurve: unresolved: {warning}", file=sys.stderr)
        elif arguments.command == "import-actions":
            inputs = [arguments.plan, arguments.jobs]
            sidecar = arguments.provenance_output
            output = arguments.output
            snapshot = arguments.output_dir
            if snapshot is not None and sidecar is not None:
                raise ValueError("use --provenance-output with --output")
            if output is not None and sidecar is not None:
                check_destinations([output, sidecar], [])

            workflow, metadata = import_actions_with_provenance(read_json(inputs[0]), read_json(inputs[1]))
            workflow_text = json_text(workflow_data(workflow))
            provenance_text = json_text(actions_provenance_data(workflow, metadata))
            if snapshot is not None:
                generation = publish(
                    snapshot,
                    {"workflow.json": workflow_text, "provenance.json": provenance_text},
                    inputs,
                    kind=ACTIONS_IMPORT,
                )
                output = generation / "workflow.json"
                sidecar = generation / "provenance.json"
            else:
                files = {sidecar: provenance_text} if sidecar is not None else {}
                files[output] = workflow_text
                replace_outputs(files, inputs)

            print(f"Imported {len(workflow.jobs)} jobs to {output}")
            if sidecar is not None:
                print(f"Provenance   {sidecar}")
            if snapshot is not None:
                print(f"Current      {snapshot / CURRENT}")
        elif arguments.command == "import-gitlab":
            check_destinations([arguments.output], [arguments.jobs])
            workflow, stages, columns = read_gitlab_jobs(arguments.jobs, arguments.target)
            _write(arguments.output, json_text(workflow_data(workflow)))
            print(f"Imported {len(workflow.jobs)} GitLab jobs to {arguments.output} using stages {' > '.join(stages)}.")
            print(f"Fields used: {', '.join(columns)}.")
        elif arguments.command == "verify":
            snapshot = arguments.output_dir
            workflow_path, certificate_path = arguments.workflow, arguments.certificate
            if arguments.check_report and snapshot is None:
                raise ValueError("--check-report requires --output-dir")
            if snapshot is not None:
                if workflow_path is not None or certificate_path is not None:
                    raise ValueError("choose either --output-dir or the workflow and certificate paths")
                if arguments.finish_at is not None or arguments.decimal_comma_csv:
                    raise ValueError("--finish-at and --decimal-comma-csv require explicit workflow and certificate paths")
                pointer = snapshot / CURRENT
                if not pointer.exists() and not pointer.is_symlink():
                    raise ValueError(f"no saved calculation in {snapshot}. Run analyze or demo with --details")
                generation = current_generation(snapshot, expected_kind=ANALYSIS)
                workflow_path, certificate_path = generation / "workflow.json", generation / "certificate.json"
            if workflow_path is None or certificate_path is None:
                raise ValueError("provide --output-dir or both workflow and certificate paths")
            workflow = _read_workflow(workflow_path, decimal_comma=arguments.decimal_comma_csv)
            if arguments.finish_at is not None:
                workflow = _finish_at_workflow(workflow, arguments.finish_at, workflow_path)
            segments = verify_certificate(workflow, read_json(certificate_path))
            if arguments.check_report:
                report_path = snapshot / "report.html"
                check_report_generation(generation, report_path)
            label = "speedup range" if len(segments) == 1 else "speedup ranges"
            print(f"Verified {len(segments)} {label} for the declared workflow.")
            print("Within each range, the same chain of jobs determines when the workflow finishes.")
            if arguments.check_report:
                print(f"Verified the report at {report_path}.")
        else:
            if not arguments.title.strip() or len(arguments.title) > 120:
                raise ValueError("report title must contain 1 to 120 characters")
            workflow_path = arguments.workflow
            selected_columns = {}
            workflow = _read_workflow(
                workflow_path, selected_columns=selected_columns, decimal_comma=arguments.decimal_comma_csv,
            )
            inputs = [workflow_path]
            metadata = None
            if arguments.provenance is not None:
                inputs.append(arguments.provenance)
                metadata = parse_actions_provenance(workflow, read_json(arguments.provenance))
            if arguments.finish_at is not None:
                workflow = _finish_at_workflow(workflow, arguments.finish_at, workflow_path)
                if metadata is not None:
                    # The sidecar measures the full run, with no per-job timestamps.
                    metadata.pop("observed_span_ms")
            _generate(
                workflow, arguments.output_dir, arguments.title, inputs,
                provenance=metadata, markdown=arguments.format == "markdown", details=arguments.details,
                factor=arguments.speedup, finish_at=arguments.finish_at,
            )
            if "queue_s" in selected_columns:
                print(f"Queue time column: {selected_columns['queue_s']!r}.", file=sys.stderr)
    except (ValueError, OSError, RecursionError) as exc:
        print(f"gatecurve: error: {exc}", file=sys.stderr)
        return 2
    return 0
