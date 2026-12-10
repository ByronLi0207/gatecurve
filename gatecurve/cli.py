"""Command-line entry points."""

import argparse
import os
import sys
from collections import Counter
from fractions import Fraction
from pathlib import Path
from tempfile import NamedTemporaryFile

from . import __version__
from .actions import draft_plan, import_actions_with_provenance
from .actions_capture import capture_public_attempt, read_workflow_yaml
from .actions_topology import infer_draft_plan
from .core import sweep, verify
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


def _summary_lines(workflow, segments, *, markdown=False):
    """Describe the curve in words: the time now, each switch of bottleneck, and the floor."""
    def job_label(job_id):
        return f"`{job_id}`" if markdown else job_id

    def chain(segment):
        return " > ".join(job_label(job_id) for job_id in segment.path)

    def speedup(factor, hundredths, count):
        if markdown or factor.denominator == 1 or hundredths == 100 or count > 1:
            return f"{factor}x"
        return f"{hundredths // 100}.{hundredths % 100:02d}x"

    def duration(segment, fraction):
        milliseconds = segment.fixed_ms + fraction * segment.targeted_ms
        if markdown and milliseconds.denominator != 1:
            return f"{milliseconds / 1000} s"
        return format_seconds(milliseconds)

    current = segments[-1]
    targets = [job_label(job.id) for job in workflow.jobs if job.target]
    lines = [
        f"Pipeline time now: {duration(current, 1)}. Limited by: {chain(current)}",
    ]
    if markdown:
        lines.append("")
    lines.append(f"Target jobs: {', '.join(targets) if targets else 'none'}")
    switches = [(upper.lo, upper, lower) for lower, upper in zip(segments, segments[1:]) if upper.lo > 0]
    if switches:
        switches.reverse()
        factors = [1 / x for x, _, _ in switches]
        rounded = [round(factor * 100) for factor in factors]
        counts = Counter(rounded)
        rows = [
            (speedup(factor, value, counts[value]), duration(upper, x), chain(lower))
            for (x, upper, lower), factor, value in zip(switches, factors, rounded)
        ]
        header = ("Speedup of target jobs", "Pipeline time", "Then limited by")
        lines.append("")
        if markdown:
            lines.extend("| " + " | ".join(row) + " |" for row in (header, ("---", "---", "---"), *rows))
        else:
            widths = [max(len(header[i]), *(len(row[i]) for row in rows)) for i in range(2)]
            lines.append("  ".join((header[0].ljust(widths[0]), header[1].ljust(widths[1]), header[2])))
            lines.extend("  ".join((row[0].ljust(widths[0]), row[1].ljust(widths[1]), row[2])) for row in rows)
    if markdown:
        lines.append("")
    floor = format_seconds(segments[0].fixed_ms)
    if segments[0].targeted_ms == 0 and len(segments) > 1:
        lines.append(f"Beyond that the target jobs no longer matter: the pipeline stays at {floor}.")
    elif segments[0].targeted_ms == 0:
        lines.append(f"The pipeline stays at {floor} at every speedup.")
    else:
        lines.append(f"With unlimited speedup the pipeline approaches {floor}.")
    return lines


def _generate(workflow, output: Path, title: str, input_paths=(), include_workflow=False, provenance=None, *, markdown=False):
    segments = sweep(workflow)
    verify(workflow, segments)
    baseline = segments[-1].fixed_ms + segments[-1].targeted_ms
    if provenance is not None and Fraction(provenance["observed_span_ms"]) < baseline:
        raise ValueError("the sidecar observed span is below the modeled baseline")
    report = make_html(workflow, segments, title, provenance=provenance)
    artifacts = {
        "certificate.json": json_text(certificate_data(workflow, segments)),
        "report.html": report,
        "workflow.json": json_text(workflow_data(workflow)),
    }
    aliases = ("certificate.json", "report.html")
    if include_workflow:
        aliases += ("workflow.json",)
    generation = publish(output, artifacts, input_paths, kind=ANALYSIS, aliases=aliases)

    for line in _summary_lines(workflow, segments, markdown=markdown):
        print(line)
    if markdown:
        return
    print()
    print(f"Report       {generation / 'report.html'}")
    print(f"Workflow     {generation / 'workflow.json'}")
    print(f"Certificate  {generation / 'certificate.json'}")
    print(f"Current      {output / CURRENT}")


def _parser():
    parser = argparse.ArgumentParser(
        prog="gatecurve",
        description="Calculate exact CI speedup curves from an offline job dependency graph.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)

    demo = commands.add_parser("demo", help="reproduce the bundled synthetic CI example")
    demo.add_argument("--output-dir", type=Path, default=Path("build/demo"))

    analyze = commands.add_parser("analyze", help="generate a report and a certificate")
    analyze.add_argument("workflow", type=Path, help="workflow JSON or job timing CSV")
    analyze.add_argument("--output-dir", type=Path, default=Path("build/report"))
    analyze.add_argument("--title", default="Workflow speedup")
    analyze.add_argument("--provenance", type=Path, help="optional Actions timing sidecar")
    analyze.add_argument("--format", choices=("text", "markdown"), default="text", help="standard output summary format")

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

    check = commands.add_parser("verify", help="check a certificate against its input workflow")
    check.add_argument("workflow", type=Path, nargs="?")
    check.add_argument("certificate", type=Path, nargs="?")
    check.add_argument("--output-dir", type=Path, help="verify the current analysis snapshot's workflow and certificate")
    check.add_argument("--check-report", action="store_true", help="also check the HTML bytes against the generation digest")
    return parser


def main(argv=None) -> int:
    arguments = _parser().parse_args(argv)
    try:
        if arguments.command == "demo":
            _generate(demo_workflow(), arguments.output_dir, "Release pipeline", include_workflow=True)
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
            if output is not None and sidecar is not None and sidecar.resolve() == output.resolve():
                raise ValueError("workflow and provenance outputs must be distinct")

            workflow, metadata = import_actions_with_provenance(read_json(inputs[0]), read_json(inputs[1]))
            workflow_text = json_text(workflow_data(workflow))
            provenance_text = json_text(actions_provenance_data(workflow, metadata))
            if snapshot is not None:
                generation = publish(
                    snapshot,
                    {"workflow.json": workflow_text, "provenance.json": provenance_text},
                    inputs,
                    kind=ACTIONS_IMPORT,
                    aliases=(),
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
        elif arguments.command == "verify":
            snapshot = arguments.output_dir
            workflow_path, certificate_path = arguments.workflow, arguments.certificate
            if arguments.check_report and snapshot is None:
                raise ValueError("--check-report requires --output-dir")
            if snapshot is not None:
                if workflow_path is not None or certificate_path is not None:
                    raise ValueError("choose either --output-dir or the workflow and certificate paths")
                generation = current_generation(snapshot, expected_kind=ANALYSIS)
                workflow_path, certificate_path = generation / "workflow.json", generation / "certificate.json"
            if workflow_path is None or certificate_path is None:
                raise ValueError("provide --output-dir or both workflow and certificate paths")
            workflow = parse_workflow(read_json(workflow_path))
            segments = verify_certificate(workflow, read_json(certificate_path))
            if arguments.check_report:
                check_report_generation(generation)
                print("Verified the report bytes against the generation digest.")
            label = "segment" if len(segments) == 1 else "segments"
            print(f"Verified {len(segments)} {label} across the full interval [0, 1].")
        else:
            if not arguments.title.strip() or len(arguments.title) > 120:
                raise ValueError("report title must contain 1 to 120 characters")
            workflow_path = arguments.workflow
            if workflow_path.suffix.casefold() == ".csv":
                workflow = read_workflow_csv(workflow_path)
            else:
                try:
                    workflow = parse_workflow(read_json(workflow_path))
                except ValueError as exc:
                    raise ValueError(f"{workflow_path}: {exc}") from exc
            inputs = [workflow_path]
            metadata = None
            if arguments.provenance is not None:
                inputs.append(arguments.provenance)
                metadata = parse_actions_provenance(workflow, read_json(arguments.provenance))
            _generate(
                workflow, arguments.output_dir, arguments.title, inputs,
                provenance=metadata, markdown=arguments.format == "markdown",
            )
    except (ValueError, OSError, RecursionError) as exc:
        print(f"gatecurve: error: {exc}", file=sys.stderr)
        return 2
    return 0
