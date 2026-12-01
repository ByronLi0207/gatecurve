"""Command-line entry points."""

import argparse
import os
import shutil
import sys
from contextlib import contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile, mkdtemp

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


@contextmanager
def _output_lock(output: Path):
    path = output / ".gatecurve.lock"
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError("output lock must be a regular file")
    with path.open("a+b") as lock:
        if os.name == "nt":
            import msvcrt

            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            fcntl.flock(lock, fcntl.LOCK_EX)
        yield  # Closing the file releases the lock on both platforms.


def _publish(output: Path, artifacts: dict[str, str], inputs) -> None:
    """Stage all writes, then publish under a writer lock with rollback."""
    destinations = [output / name for name in artifacts]
    _check_destinations(destinations, inputs)
    output.mkdir(parents=True, exist_ok=True)

    with _output_lock(output):
        _check_destinations(destinations, inputs)
        stage = Path(mkdtemp(dir=output, prefix=".gatecurve-"))
        keep_stage = False
        try:
            backup = stage / "previous"
            backup.mkdir()
            for destination in destinations:
                name = destination.name
                with (stage / name).open("w", encoding="utf-8", newline="\n") as stream:
                    stream.write(artifacts[name])
                if destination.exists():
                    shutil.copy2(destination, backup / name)

            try:
                for destination in destinations:
                    os.replace(stage / destination.name, destination)
            except BaseException:
                for destination in reversed(destinations):
                    if (stage / destination.name).exists():
                        continue
                    previous = backup / destination.name
                    try:
                        if previous.exists():
                            os.replace(previous, destination)
                        else:
                            destination.unlink()
                    except OSError:
                        keep_stage = True
                if keep_stage:
                    raise OSError(f"publication rollback was incomplete; backups are in {backup}")
                raise
        finally:
            if not keep_stage:
                shutil.rmtree(stage, ignore_errors=True)


def _generate(workflow, output: Path, title: str, input_paths=(), include_workflow=False):
    segments = sweep(workflow)
    verify(workflow, segments)
    artifacts = {
        "certificate.json": json_text(certificate_data(workflow, segments)),
        "report.html": make_html(workflow, segments, title),
    }
    if include_workflow:
        artifacts["workflow.json"] = json_text(workflow_data(workflow))
    _publish(output, artifacts, input_paths)

    baseline = segments[-1].fixed_ms + segments[-1].targeted_ms
    floor = segments[0].fixed_ms
    print(f"Modeled baseline {format_seconds(baseline)}  |  Zero-time limit {format_seconds(floor)}")
    segment_label = "segment" if len(segments) == 1 else "segments"
    switch_label = "switch" if len(segments) == 2 else "switches"
    print(f"{len(segments)} path {segment_label}  |  {len(segments) - 1} interior {switch_label}")
    print(f"Report       {output / 'report.html'}")
    print(f"Certificate  {output / 'certificate.json'}")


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
