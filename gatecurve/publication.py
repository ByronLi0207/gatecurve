"""Publish a report and its evidence as one readable snapshot."""

import hashlib
import os
import re
import shutil
from contextlib import ExitStack, contextmanager
from pathlib import Path
from tempfile import mkdtemp
from typing import Optional

from .formats import json_text, read_json

CURRENT = "current.json"
GENERATIONS = ".gatecurve-generations"
GENERATION_PATH = re.compile(r"\.gatecurve-generations/[0-9a-f]{64}")
ANALYSIS = "analysis"
ACTIONS_IMPORT = "actions-import"
_LOCK_NAME = ".gatecurve.lock"
_SNAPSHOT_ARTIFACTS = {
    ANALYSIS: ("workflow.json", "certificate.json", "report.html"),
    ACTIONS_IMPORT: ("workflow.json", "provenance.json"),
}


def _same_location(first: Path, second: Path) -> bool:
    if first.resolve() == second.resolve():
        return True
    try:
        return first.samefile(second)
    except (FileNotFoundError, NotADirectoryError):
        return False


def _output_collision(first: Path, second: Path) -> ValueError:
    return ValueError(f"outputs {first} and {second} refer to the same file. Choose distinct output paths")


def check_destinations(destinations, inputs):
    protected = tuple(inputs)
    checked = []
    for path in destinations:
        for source in protected:
            if _same_location(path, source):
                raise ValueError(f"output {path} would overwrite an input file, {source}. Choose a different output path")
        for previous in checked:
            if _same_location(path, previous):
                raise _output_collision(previous, path)
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise ValueError(f"output {path} must be a regular file or a new path")
        checked.append(path)


@contextmanager
def _writer_lock(output: Path):
    path = output / _LOCK_NAME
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


def _check_generation_directory(generation: Path) -> None:
    if generation.is_symlink() or generation.parent.is_symlink() or not generation.is_dir():
        raise ValueError("current snapshot directory is unavailable")


def _legacy_snapshot_kind(generation: Path) -> str:
    _check_generation_directory(generation)
    files = {path.name for path in generation.iterdir() if path.is_file() and not path.is_symlink()}
    matching = [kind for kind, names in _SNAPSHOT_ARTIFACTS.items() if files.issuperset(names)]
    if len(matching) != 1:
        raise ValueError("cannot determine the kind of the legacy snapshot. Use a separate --output-dir")
    return matching[0]


def _read_pointer(path: Path) -> tuple[Path, str]:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"{CURRENT} must be a regular file")
    invalid = f"{CURRENT} does not contain a Gatecurve snapshot pointer"
    try:
        pointer = read_json(path)
    except ValueError as exc:
        raise ValueError(invalid) from exc
    if not isinstance(pointer, dict):
        raise ValueError(invalid)
    version, relative = pointer.get("schema_version"), pointer.get("generation")
    if type(version) is not int or not isinstance(relative, str) or not GENERATION_PATH.fullmatch(relative):
        raise ValueError(invalid)
    generation = path.parent / relative
    if version == 1 and set(pointer) == {"schema_version", "generation"}:
        return generation, _legacy_snapshot_kind(generation)
    if version == 2 and set(pointer) == {"schema_version", "generation", "kind"}:
        kind = pointer["kind"]
        if isinstance(kind, str) and kind in _SNAPSHOT_ARTIFACTS:
            return generation, kind
    raise ValueError(invalid)


def current_generation(output: Path, *, expected_kind: Optional[str] = None) -> Path:
    """Resolve the pointer once and require the requested artifact kind."""
    generation, kind = _read_pointer(output / CURRENT)
    if expected_kind is not None and kind != expected_kind:
        raise ValueError(f"{output} contains an {kind} snapshot. Use the output directory from gatecurve analyze or demo")
    _check_generation_directory(generation)
    return generation


def _generation_digest(artifacts: dict[str, str]) -> str:
    return hashlib.sha256(json_text(sorted(artifacts.items())).encode("utf-8")).hexdigest()


def check_report_generation(generation: Path, report: Path) -> None:
    """Check the public report against the content-addressed analysis snapshot."""
    artifacts = {}
    for name in _SNAPSHOT_ARTIFACTS[ANALYSIS]:
        path = generation / name
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"the report generation needs a regular {name} file")
        artifacts[name] = path.read_bytes().decode("utf-8")
    if _generation_digest(artifacts) != generation.name:
        raise ValueError("report generation digest does not match its published files")
    if report.is_symlink() or not report.is_file():
        raise ValueError(f"expected a regular report file at {report}")
    if report.read_bytes() != artifacts["report.html"].encode("utf-8"):
        raise ValueError(f"{report} differs from the last report saved with --details")


def _install_generation(stage: Path, generation: Path, artifacts: dict[str, bytes]) -> None:
    if generation.is_symlink() or (generation.exists() and not generation.is_dir()):
        raise ValueError("snapshot path must be a directory or a new path")
    if generation.exists():
        for name, expected in artifacts.items():
            path = generation / name
            if path.is_symlink() or not path.is_file() or path.read_bytes() != expected:
                raise ValueError(f"existing snapshot differs from the generated artifacts: {generation}")
        return

    stage.mkdir()
    for name, data in artifacts.items():
        (stage / name).write_bytes(data)
    os.replace(stage, generation)


class _RollbackError(OSError):
    pass


@contextmanager
def _staging_directory(parent: Path):
    stage = Path(mkdtemp(dir=parent, prefix=".gatecurve-"))
    keep = False
    try:
        yield stage
    except _RollbackError:
        keep = True
        raise
    finally:
        if not keep:
            shutil.rmtree(stage, ignore_errors=True)


def _replace_batch(replacements, backups) -> None:
    """Replace staged files in order, restoring earlier paths after a failure."""
    try:
        for source, destination in replacements:
            os.replace(source, destination)
    except BaseException as failure:
        # A signal can arrive after the final replacement has committed.
        if not replacements[-1][0].exists():
            raise
        incomplete = []
        for source, destination in reversed(replacements):
            if source.exists():
                continue
            previous = backups.get(destination)
            try:
                if previous is None:
                    destination.unlink()
                else:
                    os.replace(previous, destination)
            except OSError:
                incomplete.append(str(previous if previous is not None else destination))
        if incomplete:
            details = ", ".join(incomplete)
            raise _RollbackError(f"publication rollback was incomplete; recovery paths: {details}") from failure
        raise


def replace_outputs(contents: dict[Path, str], inputs) -> None:
    """Stage explicit import outputs on their respective filesystems."""
    paths = list(contents)
    for path in paths:
        if _same_location(path, path.parent / _LOCK_NAME):
            raise ValueError(f"output {path} would replace the writer lock. Choose a different output path")
    check_destinations(paths, inputs)
    parents = {}
    directories = {}
    for path in paths:
        parent = path.parent.resolve()
        parent.mkdir(parents=True, exist_ok=True)
        info = parent.stat()
        identity = (info.st_dev, info.st_ino)
        parents[path] = identity
        directories[identity] = parent

    with ExitStack() as stack:
        # Different spellings of one directory share the same lock and stage.
        for identity in sorted(directories):
            stack.enter_context(_writer_lock(directories[identity]))
        check_destinations(paths, inputs)
        stages = {}
        for identity, parent in directories.items():
            stage = stack.enter_context(_staging_directory(parent))
            (stage / "new").mkdir()
            stages[identity] = stage
        replacements = []
        backups = {}
        for index, destination in enumerate(paths):
            if _same_location(destination, destination.parent / _LOCK_NAME):
                raise ValueError(f"output {destination} would replace the writer lock. Choose a different output path")
            stage = stages[parents[destination]]
            # Reserve the actual filenames so the filesystem decides which names alias.
            source = stage / "new" / destination.name
            try:
                with source.open("xb") as file:
                    file.write(contents[destination].encode("utf-8"))
            except FileExistsError:
                for other_source, other_destination in replacements:
                    if _same_location(source, other_source):
                        raise _output_collision(other_destination, destination) from None
                raise
            if destination.exists():
                previous = stage / f"previous-{index}"
                shutil.copy2(destination, previous)
                backups[destination] = previous
            replacements.append((source, destination))
        _replace_batch(replacements, backups)


def publish(output: Path, artifacts: dict[str, str], inputs, *, kind: str) -> Path:
    """Keep immutable artifacts together and replace their current pointer last."""
    if kind not in _SNAPSHOT_ARTIFACTS or artifacts.keys() != set(_SNAPSHOT_ARTIFACTS[kind]):
        raise ValueError(f"unexpected artifacts for snapshot kind {kind!r}")
    destinations = [output / "report.html"] if kind == ANALYSIS else []
    current = output / CURRENT
    check_destinations([*destinations, current], inputs)
    output.mkdir(parents=True, exist_ok=True)

    digest = _generation_digest(artifacts)
    generation_path = Path(GENERATIONS) / digest
    generation = output / generation_path
    contents = {name: text.encode("utf-8") for name, text in artifacts.items()}
    pointer = json_text({"schema_version": 2, "kind": kind, "generation": generation_path.as_posix()})

    with _writer_lock(output):
        check_destinations([*destinations, current], inputs)
        if current.exists():
            _, current_kind = _read_pointer(current)
            if current_kind != kind:
                raise ValueError(f"{output} already contains an {current_kind} snapshot. Use a separate --output-dir for {kind}")
        if generation.parent.is_symlink():
            raise ValueError("snapshot directory must not be a symbolic link")
        generation.parent.mkdir(exist_ok=True)

        with _staging_directory(output) as stage:
            backup = stage / "previous"
            backup.mkdir()
            replacements = []
            backups = {}
            for destination in destinations:
                name = destination.name
                source = stage / name
                source.write_bytes(contents[name])
                if destination.exists():
                    previous = backup / name
                    shutil.copy2(destination, previous)
                    backups[destination] = previous
                replacements.append((source, destination))
            staged_current = stage / CURRENT
            staged_current.write_bytes(pointer.encode("utf-8"))
            _install_generation(stage / "generation", generation, contents)
            replacements.append((staged_current, current))
            _replace_batch(replacements, backups)

    return generation
