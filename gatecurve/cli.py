"""Command-line entry points."""

import argparse
import os
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile

from . import __version__
from .actions import draft_plan, import_actions_with_provenance
from .core import sweep, verify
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
from .publication import CURRENT, check_destinations, current_generation, publish
from .report import format_seconds, make_html


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(
        dir=path.parent, prefix=".gatecurve-", delete=False, mode="w", encoding="utf-8", newline="\n"
    ) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(content)
            stream.close()
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def _generate(workflow, output: Path, title: str, input_paths=(), include_workflow=False, provenance=None):
    segments = sweep(workflow)
    verify(workflow, segments)
    report = make_html(workflow, segments, title, provenance=provenance)
    artifacts = {
        "certificate.json": json_text(certificate_data(workflow, segments)),
        "report.html": report,
        "workflow.json": json_text(workflow_data(workflow)),
    }
    generation = publish(output, artifacts, input_paths, include_workflow=include_workflow)

    baseline = segments[-1].fixed_ms + segments[-1].targeted_ms
    floor = segments[0].fixed_ms
    print(f"Modeled baseline {format_seconds(baseline)}  |  Zero-time limit {format_seconds(floor)}")
    segment_label = "segment" if len(segments) == 1 else "segments"
    switch_label = "switch" if len(segments) == 2 else "switches"
    print(f"{len(segments)} path {segment_label}  |  {len(segments) - 1} interior {switch_label}")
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
    analyze.add_argument("workflow", type=Path)
    analyze.add_argument("--output-dir", type=Path, default=Path("build/report"))
    analyze.add_argument("--title", default="Workflow speedup")
    analyze.add_argument("--provenance", type=Path, help="optional Actions timing sidecar")

    draft = commands.add_parser("draft-actions-plan", help="draft job names and IDs from an archived attempt")
    draft.add_argument("jobs", type=Path)
    draft.add_argument("--output", type=Path, required=True)

    importer = commands.add_parser("import-actions", help="convert archived GitHub Actions job timing")
    importer.add_argument("plan", type=Path)
    importer.add_argument("jobs", type=Path)
    importer.add_argument("--output", type=Path, required=True)
    importer.add_argument("--provenance-output", type=Path, help="optional destination for an Actions timing sidecar")

    check = commands.add_parser("verify", help="check a certificate against its input workflow")
    check.add_argument("workflow", type=Path, nargs="?")
    check.add_argument("certificate", type=Path, nargs="?")
    check.add_argument("--output-dir", type=Path, help="verify the current published snapshot")
    return parser


def main(argv=None) -> int:
    arguments = _parser().parse_args(argv)
    try:
        if arguments.command == "demo":
            _generate(demo_workflow(), arguments.output_dir, "Release pipeline", include_workflow=True)
        elif arguments.command == "draft-actions-plan":
            check_destinations([arguments.output], [arguments.jobs])
            plan = draft_plan(read_json(arguments.jobs))
            _write(arguments.output, json_text(plan))
            print(f"Drafted {len(plan['jobs'])} jobs to {arguments.output}. Fill in needs and target before analysis.")
        elif arguments.command == "import-actions":
            outputs = [arguments.output]
            sidecar = arguments.provenance_output
            if sidecar is not None:
                if sidecar.resolve() == arguments.output.resolve():
                    raise ValueError("workflow and provenance outputs must be distinct")
                outputs.append(sidecar)
            check_destinations(outputs, [arguments.plan, arguments.jobs])
            workflow, metadata = import_actions_with_provenance(
                read_json(arguments.plan), read_json(arguments.jobs)
            )
            if sidecar is not None:
                _write(sidecar, json_text(actions_provenance_data(workflow, metadata)))
            _write(arguments.output, json_text(workflow_data(workflow)))
            print(f"Imported {len(workflow.jobs)} jobs to {arguments.output}")
            if sidecar is not None:
                print(f"Provenance   {sidecar}")
        elif arguments.command == "verify":
            snapshot = arguments.output_dir
            workflow_path, certificate_path = arguments.workflow, arguments.certificate
            if snapshot is not None:
                if workflow_path is not None or certificate_path is not None:
                    raise ValueError("choose either --output-dir or the workflow and certificate paths")
                generation = current_generation(snapshot)
                workflow_path, certificate_path = generation / "workflow.json", generation / "certificate.json"
            if workflow_path is None or certificate_path is None:
                raise ValueError("provide --output-dir or both workflow and certificate paths")
            workflow = parse_workflow(read_json(workflow_path))
            segments = verify_certificate(workflow, read_json(certificate_path))
            label = "segment" if len(segments) == 1 else "segments"
            print(f"Verified {len(segments)} {label} across the full interval [0, 1].")
        else:
            if not arguments.title.strip() or len(arguments.title) > 120:
                raise ValueError("report title must contain 1 to 120 characters")
            workflow = parse_workflow(read_json(arguments.workflow))
            inputs = [arguments.workflow]
            metadata = None
            if arguments.provenance is not None:
                inputs.append(arguments.provenance)
                metadata = parse_actions_provenance(workflow, read_json(arguments.provenance))
            _generate(workflow, arguments.output_dir, arguments.title, inputs, provenance=metadata)
    except (ValueError, OSError, RecursionError) as exc:
        print(f"gatecurve: error: {exc}", file=sys.stderr)
        return 2
    return 0
