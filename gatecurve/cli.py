"""Command-line entry points."""

import argparse
import os
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile

from . import __version__
from .actions import import_actions
from .core import sweep, verify
from .demo import demo_workflow
from .formats import (
    certificate_data,
    json_text,
    parse_workflow,
    read_json,
    verify_certificate,
    workflow_data,
)
from .report import format_seconds, make_html


def _check_destinations(destinations, inputs):
    protected = {path.resolve() for path in inputs}
    if any(path.resolve() in protected for path in destinations):
        raise ValueError("output would overwrite an input file")
    if any(path.is_symlink() or (path.exists() and not path.is_file()) for path in destinations):
        raise ValueError("output must be a regular file or a new path")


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


def _generate(workflow, output: Path, title: str, input_paths=(), include_workflow=False):
    certificate = output / "certificate.json"
    report = output / "report.html"
    destinations = [certificate, report]
    if include_workflow:
        destinations.append(output / "workflow.json")
    _check_destinations(destinations, input_paths)

    segments = sweep(workflow)
    verify(workflow, segments)
    report_text = make_html(workflow, segments, title)
    certificate_text = json_text(certificate_data(workflow, segments))

    if include_workflow:
        _write(output / "workflow.json", json_text(workflow_data(workflow)))
    _write(certificate, certificate_text)
    _write(report, report_text)

    baseline = segments[-1].fixed_ms + segments[-1].targeted_ms
    floor = segments[0].fixed_ms
    print(f"Baseline {format_seconds(baseline)}  |  Zero-time limit {format_seconds(floor)}")
    print(f"{len(segments)} path segments  |  {len(segments) - 1} interior switches")
    print(f"Report       {report}")
    print(f"Certificate  {certificate}")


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

    importer = commands.add_parser("import-actions", help="convert archived GitHub Actions job timing")
    importer.add_argument("plan", type=Path)
    importer.add_argument("jobs", type=Path)
    importer.add_argument("--output", type=Path, required=True)

    check = commands.add_parser("verify", help="check a certificate against its input workflow")
    check.add_argument("workflow", type=Path)
    check.add_argument("certificate", type=Path)
    return parser


def main(argv=None) -> int:
    arguments = _parser().parse_args(argv)
    try:
        if arguments.command == "demo":
            _generate(demo_workflow(), arguments.output_dir, "Release pipeline", include_workflow=True)
        elif arguments.command == "import-actions":
            _check_destinations([arguments.output], [arguments.plan, arguments.jobs])
            workflow = import_actions(read_json(arguments.plan), read_json(arguments.jobs))
            _write(arguments.output, json_text(workflow_data(workflow)))
            print(f"Imported {len(workflow.jobs)} jobs to {arguments.output}")
        else:
            workflow = parse_workflow(read_json(arguments.workflow))
            if arguments.command == "verify":
                segments = verify_certificate(workflow, read_json(arguments.certificate))
                print(f"Verified {len(segments)} segments across the full interval [0, 1].")
            else:
                if not arguments.title.strip() or len(arguments.title) > 120:
                    raise ValueError("report title must contain 1 to 120 characters")
                _generate(workflow, arguments.output_dir, arguments.title, [arguments.workflow])
    except (ValueError, OSError, RecursionError) as exc:
        print(f"gatecurve: error: {exc}", file=sys.stderr)
        return 2
    return 0
