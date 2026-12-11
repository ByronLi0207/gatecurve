"""Exact makespan envelopes for finish-to-start job dependencies."""

from dataclasses import dataclass, field
from fractions import Fraction
from heapq import heapify, heappop, heappush
import re
from types import MappingProxyType
from typing import Mapping


_JOB_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}")
_MAX_JOBS = 10_000
_MAX_DEPENDENCIES = 200_000
_MAX_DURATION_MS = 10**12
_ZERO = Fraction(0)
_ONE = Fraction(1)


class _DependencyCycle(ValueError):
    def __init__(self, job_id: str, need: str) -> None:
        self.job_id = job_id
        super().__init__(
            f"workflow contains a dependency cycle: {job_id!r} depends on {need!r}. "
            "Remove or correct a dependency in the cycle."
        )


@dataclass(frozen=True)
class Job:
    """One job with a runtime, named prerequisites, and an optional fixed wait."""

    id: str
    duration_ms: int
    needs: tuple[str, ...] = ()
    target: bool = False
    queue_ms: int = 0


@dataclass(frozen=True)
class Workflow:
    """A validated DAG. Jobs and their prerequisites may appear in any order."""

    jobs: tuple[Job, ...]
    _ordered: tuple[Job, ...] = field(init=False, repr=False, compare=False)
    _parents: tuple[tuple[int, ...], ...] = field(init=False, repr=False, compare=False)
    _sinks: tuple[int, ...] = field(init=False, repr=False, compare=False)
    _index: Mapping[str, int] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if not isinstance(self.jobs, tuple):
            raise ValueError("jobs must be a tuple")
        job_count = len(self.jobs)
        if not 1 <= job_count <= _MAX_JOBS:
            raise ValueError(f"workflow has {job_count:,} jobs. Supply 1 to {_MAX_JOBS:,} jobs.")

        by_id: dict[str, Job] = {}
        edge_count = 0
        for job in self.jobs:
            if not isinstance(job, Job):
                raise ValueError("each workflow entry must be a Job")
            if not isinstance(job.id, str) or not _JOB_ID.fullmatch(job.id):
                raise ValueError(f"invalid job ID {job.id!r}")
            if job.id in by_id:
                raise ValueError(f"duplicate job ID {job.id!r}")
            if type(job.duration_ms) is not int or not 0 <= job.duration_ms <= _MAX_DURATION_MS:
                raise ValueError(f"job {job.id!r} duration_ms must be an integer from 0 to {_MAX_DURATION_MS}")
            if type(job.queue_ms) is not int or not 0 <= job.queue_ms <= _MAX_DURATION_MS:
                raise ValueError(f"job {job.id!r} queue_ms must be an integer from 0 to {_MAX_DURATION_MS}")
            if type(job.target) is not bool:
                raise ValueError(f"job {job.id!r} target must be a boolean")
            if not isinstance(job.needs, tuple) or any(not isinstance(need, str) for need in job.needs):
                raise ValueError(f"job {job.id!r} needs must be a tuple of job IDs")
            if len(set(job.needs)) != len(job.needs):
                raise ValueError(f"job {job.id!r} has a duplicate dependency")
            edge_count += len(job.needs)
            if edge_count > _MAX_DEPENDENCIES:
                raise ValueError(f"workflow exceeds {_MAX_DEPENDENCIES} dependencies")
            by_id[job.id] = job

        children: dict[str, list[str]] = {job_id: [] for job_id in by_id}
        remaining = {job.id: len(job.needs) for job in self.jobs}
        for job in self.jobs:
            for need in job.needs:
                if need not in by_id:
                    raise ValueError(f"job {job.id!r} depends on unknown job {need!r}")
                children[need].append(job.id)

        # Resolve equal topological choices by ID so ordering is reproducible.
        ready = [job_id for job_id, degree in remaining.items() if degree == 0]
        heapify(ready)
        ordered: list[Job] = []
        while ready:
            job_id = heappop(ready)
            ordered.append(by_id[job_id])
            for child in children[job_id]:
                remaining[child] -= 1
                if remaining[child] == 0:
                    heappush(ready, child)
        if len(ordered) != len(self.jobs):
            # Each blocked job still needs another blocked job. Following those
            # dependencies until a job repeats finds an edge in the cycle.
            job_id = next(job_id for job_id, degree in remaining.items() if degree)
            blocked_needs = {}
            while job_id not in blocked_needs:
                need = next(need for need in by_id[job_id].needs if remaining[need])
                blocked_needs[job_id] = need
                job_id = need
            raise _DependencyCycle(job_id, blocked_needs[job_id])

        index = {job.id: i for i, job in enumerate(ordered)}
        object.__setattr__(self, "_index", MappingProxyType(index))
        object.__setattr__(self, "_ordered", tuple(ordered))
        object.__setattr__(self, "_parents", tuple(tuple(index[p] for p in job.needs) for job in ordered))
        object.__setattr__(self, "_sinks", tuple(index[job.id] for job in ordered if not children[job.id]))


@dataclass(frozen=True)
class Segment:
    """A closed interval on which one path attains the makespan.

    Its duration is ``fixed_ms + x * targeted_ms`` for retained fraction ``x``.
    Neighboring segments agree at their shared endpoint.
    """

    lo: Fraction
    hi: Fraction
    fixed_ms: int
    targeted_ms: int
    path: tuple[str, ...]


@dataclass(frozen=True)
class _Line:
    fixed_ms: int
    targeted_ms: int
    path: tuple[str, ...]

    def value(self, x: Fraction) -> Fraction:
        return self.fixed_ms + x * self.targeted_ms


def _longest_path(workflow: Workflow, x: Fraction, slope_direction: int) -> _Line:
    """Return one optimal affine path at x using scaled integer scores."""
    numerator, denominator = x.numerator, x.denominator
    scores: list[int] = []
    slopes: list[int] = []
    fixed: list[int] = []
    predecessor: list[int] = []

    def preference(i: int) -> tuple[int, int, int]:
        return (scores[i], slope_direction * slopes[i], -i)

    for job, parents in zip(workflow._ordered, workflow._parents):
        parent = max(parents, key=preference, default=-1)
        predecessor.append(parent)
        fixed_ms = (fixed[parent] if parent >= 0 else 0) + job.queue_ms
        targeted_ms = slopes[parent] if parent >= 0 else 0
        if job.target:
            targeted_ms += job.duration_ms
        else:
            fixed_ms += job.duration_ms
        fixed.append(fixed_ms)
        slopes.append(targeted_ms)
        scores.append(fixed_ms * denominator + targeted_ms * numerator)

    end = max(workflow._sinks, key=preference)
    path: list[str] = []
    node = end
    while node >= 0:
        path.append(workflow._ordered[node].id)
        node = predecessor[node]
    return _Line(fixed[end], slopes[end], tuple(reversed(path)))


def sweep(workflow: Workflow) -> tuple[Segment, ...]:
    """Find every positive-width regime on the retained-time interval [0, 1].

    The makespan is the upper envelope of all source-to-sink affine paths.
    Each oracle call uses a single topological pass. For two endpoint-optimal
    lines, their intersection either exposes a new line or proves that both
    lines are optimal up to the intersection from their respective endpoints.
    """
    # Endpoint slope preferences select paths that remain optimal just inside.
    left = _longest_path(workflow, _ZERO, slope_direction=1)
    right = _longest_path(workflow, _ONE, slope_direction=-1)
    pending = [(_ZERO, _ONE, left, right)]
    segments: list[Segment] = []

    def add(lo: Fraction, hi: Fraction, line: _Line) -> None:
        if lo == hi:
            return
        if segments and (segments[-1].fixed_ms, segments[-1].targeted_ms) == (line.fixed_ms, line.targeted_ms):
            prior = segments.pop()
            segments.append(Segment(prior.lo, hi, prior.fixed_ms, prior.targeted_ms, prior.path))
        else:
            segments.append(Segment(lo, hi, line.fixed_ms, line.targeted_ms, line.path))

    while pending:
        lo, hi, line_left, line_right = pending.pop()
        if line_left.targeted_ms == line_right.targeted_ms:
            # Equal slopes at opposite optimal endpoints imply equal offsets.
            add(lo, hi, line_left)
            continue

        crossing = Fraction(line_left.fixed_ms - line_right.fixed_ms, line_right.targeted_ms - line_left.targeted_ms)
        middle = _longest_path(workflow, crossing, slope_direction=1)
        if middle.value(crossing) > line_left.value(crossing):
            pending.append((crossing, hi, middle, line_right))
            pending.append((lo, crossing, line_left, middle))
        else:
            add(lo, crossing, line_left)
            add(crossing, hi, line_right)

    return tuple(segments)


def _scalar_makespan(workflow: Workflow, x: Fraction) -> int:
    """Compute the optimal makespan multiplied by x's denominator."""
    finish_times: list[int] = []
    for job, parents in zip(workflow._ordered, workflow._parents):
        start = max((finish_times[parent] for parent in parents), default=0)
        factor = x.numerator if job.target else x.denominator
        finish_times.append(start + job.queue_ms * x.denominator + job.duration_ms * factor)
    return max(finish_times[sink] for sink in workflow._sinks)


def _verify_path(workflow: Workflow, segment: Segment, label: str) -> None:
    if not isinstance(segment.path, tuple) or not segment.path or len(segment.path) > len(workflow.jobs):
        raise ValueError(f"{label} must include a nonempty job path")
    if any(not isinstance(job_id, str) or job_id not in workflow._index for job_id in segment.path):
        raise ValueError(f"{label} path refers to an unknown job")

    indices = [workflow._index[job_id] for job_id in segment.path]
    if workflow._parents[indices[0]] or indices[-1] not in workflow._sinks:
        raise ValueError(f"{label} path must start at a source and end at a sink")
    if any(parent not in workflow._parents[child] for parent, child in zip(indices, indices[1:])):
        raise ValueError(f"{label} path uses a nonexistent dependency")

    fixed_ms = targeted_ms = 0
    for i in indices:
        job = workflow._ordered[i]
        fixed_ms += job.queue_ms
        if job.target:
            targeted_ms += job.duration_ms
        else:
            fixed_ms += job.duration_ms
    if type(segment.fixed_ms) is not int or type(segment.targeted_ms) is not int:
        raise ValueError(f"{label} coefficients must be integers")
    if (segment.fixed_ms, segment.targeted_ms) != (fixed_ms, targeted_ms):
        raise ValueError(f"{label} coefficients do not match its path")


def verify(workflow: Workflow, segments: tuple[Segment, ...]) -> None:
    """Check a complete envelope certificate, raising ValueError on failure.

    Validation uses the scalar longest-path recurrence at interval endpoints.
    A witness that attains the optimum at both endpoints dominates every
    other affine path throughout the interval by linear interpolation.
    """
    previous = _ZERO
    previous_value = _scalar_makespan(workflow, previous)
    previous_slope = -1
    for i, segment in enumerate(segments, 1):
        label = f"segment {i}"
        if not isinstance(segment, Segment):
            raise ValueError(f"{label} must be a Segment")
        lo, hi = segment.lo, segment.hi
        if not isinstance(lo, Fraction) or not isinstance(hi, Fraction):
            raise ValueError(f"{label} endpoints must be fractions")
        if lo != previous or not lo < hi <= _ONE:
            raise ValueError(f"{label} must continue coverage with a positive-width interval in [0, 1]")
        _verify_path(workflow, segment, label)
        if segment.targeted_ms <= previous_slope:
            raise ValueError(f"{label} must increase the envelope slope")

        next_value = _scalar_makespan(workflow, hi)
        for endpoint, optimum in ((lo, previous_value), (hi, next_value)):
            witnessed = segment.fixed_ms * endpoint.denominator + segment.targeted_ms * endpoint.numerator
            if witnessed != optimum:
                raise ValueError(f"{label} path is not critical at x={endpoint}")
        previous, previous_value, previous_slope = hi, next_value, segment.targeted_ms

    if previous != _ONE:
        raise ValueError("segments must cover the whole interval [0, 1]")
