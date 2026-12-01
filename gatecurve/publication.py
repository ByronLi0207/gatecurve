"""Publish a report and its evidence as one readable snapshot."""

import hashlib
import os
import re
import shutil
from contextlib import ExitStack, contextmanager
from pathlib import Path
from tempfile import mkdtemp

from .formats import json_text, read_json

CURRENT = "current.json"
GENERATIONS = ".gatecurve-generations"
GENERATION_PATH = re.compile(r"\.gatecurve-generations/[0-9a-f]{64}")


def check_destinations(destinations, inputs):
    protected = {path.resolve() for path in inputs}
    if any(path.resolve() in protected for path in destinations):
        raise ValueError("output would overwrite an input file")
    if any(path.is_symlink() or (path.exists() and not path.is_file()) for path in destinations):
        raise ValueError("output must be a regular file or a new path")


@contextmanager
def _writer_lock(output: Path):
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


def _generation_from_pointer(path: Path) -> Path:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"{CURRENT} must be a regular file")
    try:
        pointer = read_json(path)
        if (
            isinstance(pointer, dict)
            and set(pointer) == {"schema_version", "generation"}
            and type(pointer["schema_version"]) is int
            and pointer["schema_version"] == 1
            and isinstance(pointer["generation"], str)
            and GENERATION_PATH.fullmatch(pointer["generation"])
        ):
            return path.parent / pointer["generation"]
    except ValueError:
        pass
    raise ValueError(f"{CURRENT} does not contain a Gatecurve snapshot pointer")


def current_generation(output: Path) -> Path:
    """Resolve the pointer once and return a complete generation directory."""
    generation = _generation_from_pointer(output / CURRENT)
    if generation.is_symlink() or generation.parent.is_symlink() or not generation.is_dir():
        raise ValueError("current snapshot directory is unavailable")
    return generation


def _generation_digest(artifacts: dict[str, str]) -> str:
    return hashlib.sha256(json_text(sorted(artifacts.items())).encode("utf-8")).hexdigest()


def check_report_generation(generation: Path) -> None:
    """Check report bytes against the selected snapshot's content address."""
    artifacts = {}
    for name in ("workflow.json", "certificate.json", "report.html"):
        path = generation / name
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"the report generation needs a regular {name} file")
        artifacts[name] = path.read_bytes().decode("utf-8")
    if _generation_digest(artifacts) != generation.name:
        raise ValueError("report generation digest does not match its published files")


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
    if any(path.name == ".gatecurve.lock" for path in paths):
        raise ValueError("an output path would replace the writer lock")
    check_destinations(paths, inputs)
    parents = sorted({path.parent.resolve() for path in paths})
    for parent in parents:
        parent.mkdir(parents=True, exist_ok=True)

    with ExitStack() as stack:
        for parent in parents:
            stack.enter_context(_writer_lock(parent))
        check_destinations(paths, inputs)
        stages = {parent: stack.enter_context(_staging_directory(parent)) for parent in parents}
        replacements = []
        backups = {}
        for index, destination in enumerate(paths):
            stage = stages[destination.parent.resolve()]
            source = stage / f"new-{index}"
            source.write_bytes(contents[destination].encode("utf-8"))
            if destination.exists():
                previous = stage / f"previous-{index}"
                shutil.copy2(destination, previous)
                backups[destination] = previous
            replacements.append((source, destination))
        _replace_batch(replacements, backups)


def publish(output: Path, artifacts: dict[str, str], inputs, *, aliases: tuple[str, ...]) -> Path:
    """Keep immutable artifacts together and replace their current pointer last."""
    destinations = [output / name for name in aliases]
    current = output / CURRENT
    check_destinations([*destinations, current], inputs)
    output.mkdir(parents=True, exist_ok=True)

    digest = _generation_digest(artifacts)
    generation_path = Path(GENERATIONS) / digest
    generation = output / generation_path
    contents = {name: text.encode("utf-8") for name, text in artifacts.items()}
    pointer = json_text({"schema_version": 1, "generation": generation_path.as_posix()})

    with _writer_lock(output):
        check_destinations([*destinations, current], inputs)
        if current.exists():
            _generation_from_pointer(current)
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
