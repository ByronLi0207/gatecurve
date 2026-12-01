"""Publish a report and its evidence as one readable snapshot."""

import hashlib
import os
import re
import shutil
from contextlib import contextmanager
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


def publish(output: Path, artifacts: dict[str, str], inputs, *, include_workflow: bool) -> Path:
    """Keep immutable artifacts together and replace their current pointer last."""
    artifact_names = list(artifacts)
    if not include_workflow:
        artifact_names.remove("workflow.json")
    destinations = [output / name for name in artifact_names]
    current = output / CURRENT
    check_destinations([*destinations, current], inputs)
    output.mkdir(parents=True, exist_ok=True)

    digest = hashlib.sha256(json_text(sorted(artifacts.items())).encode("utf-8")).hexdigest()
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

        stage = Path(mkdtemp(dir=output, prefix=".gatecurve-"))
        keep_stage = False
        try:
            backup = stage / "previous"
            backup.mkdir()
            for destination in destinations:
                name = destination.name
                (stage / name).write_bytes(contents[name])
                if destination.exists():
                    shutil.copy2(destination, backup / name)
            staged_current = stage / CURRENT
            staged_current.write_bytes(pointer.encode("utf-8"))
            _install_generation(stage / "generation", generation, contents)

            try:
                for destination in destinations:
                    os.replace(stage / destination.name, destination)
                os.replace(staged_current, current)
            except BaseException:
                # A signal may arrive just after the pointer replacement succeeds.
                if not staged_current.exists():
                    raise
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

    return generation
