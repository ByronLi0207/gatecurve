from dataclasses import replace
from fractions import Fraction as F
from itertools import combinations
import random

import pytest

from gatecurve.core import Job, Segment, Workflow, sweep, verify


def four_branches():
    return Workflow((
        Job("a-base", 10), Job("a-fast", 90, ("a-base",), True),
        Job("b-base", 35), Job("b-fast", 60, ("b-base",), True),
        Job("c-base", 55), Job("c-fast", 30, ("c-base",), True),
        Job("d-base", 65),
        Job("gate", 0, ("a-fast", "b-fast", "c-fast", "d-base")),
    ))


def test_four_branches_have_exact_switches_and_witnesses():
    workflow = four_branches()
    expected = (
        Segment(F(0), F(1, 3), 65, 0, ("d-base", "gate")),
        Segment(F(1, 3), F(2, 3), 55, 30, ("c-base", "c-fast", "gate")),
        Segment(F(2, 3), F(5, 6), 35, 60, ("b-base", "b-fast", "gate")),
        Segment(F(5, 6), F(1), 10, 90, ("a-base", "a-fast", "gate")),
    )
    assert sweep(workflow) == expected
    assert verify(workflow, expected) is None


def test_matches_published_cmu_critical_path_baseline():
    # CMU Project Management for Construction, Table 10-4.
    # https://www.cmu.edu/cee/projects/PMbook/10_Fundamental_Scheduling_Procedures.html
    workflow = Workflow((
        Job("A", 6), Job("B", 1, ("A",)), Job("C", 8, target=True),
        Job("D", 5, ("C",)), Job("E", 9, ("B", "C")),
        Job("F", 12, ("D", "E")), Job("G", 3, ("F",)),
    ))
    segments = sweep(workflow)
    assert segments == (
        Segment(F(0), F(7, 8), 31, 0, ("A", "B", "E", "F", "G")),
        Segment(F(7, 8), F(1), 24, 8, ("C", "E", "F", "G")),
    )
    assert segments[-1].fixed_ms + segments[-1].targeted_ms == 32
    verify(workflow, segments)


def exhaustive_lines(workflow):
    jobs = {job.id: job for job in workflow.jobs}
    nonsinks = {ancestor for job in workflow.jobs for ancestor in job.needs}

    def all_lines(end):
        job = jobs[end]
        partial = {(0, 0)} if not job.needs else {
            line for ancestor in job.needs for line in all_lines(ancestor)
        }
        return {
            (fixed + (0 if job.target else job.duration_ms),
             target + (job.duration_ms if job.target else 0))
            for fixed, target in partial
        }

    return {line for sink in jobs.keys() - nonsinks for line in all_lines(sink)}


def test_random_small_dags_match_exhaustive_path_intersections():
    randomizer = random.Random(42071)
    for _ in range(150):
        jobs = tuple(
            Job(
                str(index),
                randomizer.randrange(15),
                tuple(str(earlier) for earlier in range(index) if randomizer.random() < 0.35),
                randomizer.choice((False, True)),
            )
            for index in range(randomizer.randrange(1, 9))
        )
        workflow = Workflow(jobs)
        segments = sweep(workflow)
        verify(workflow, segments)
        lines = exhaustive_lines(workflow)
        points = {F(0), F(1)}
        for (base_a, slope_a), (base_b, slope_b) in combinations(lines, 2):
            if slope_a != slope_b:
                x = F(base_b - base_a, slope_a - slope_b)
                if 0 < x < 1:
                    points.add(x)
        sorted_points = sorted(points)
        probes = points | {(a + b) / 2 for a, b in zip(sorted_points, sorted_points[1:])}
        for x in probes:
            segment = next(piece for piece in segments if piece.lo <= x <= piece.hi)
            assert segment.fixed_ms + x * segment.targeted_ms == max(
                fixed + x * target for fixed, target in lines
            )


def test_tie_only_paths_do_not_add_zero_width_intervals():
    # All three affine paths meet at x=1/2, but only two have positive-width regimes.
    workflow = Workflow((
        Job("fixed", 5), Job("middle-fixed", 2),
        Job("middle-fast", 6, ("middle-fixed",), True), Job("fast", 10, target=True),
    ))
    assert sweep(workflow) == (
        Segment(F(0), F(1, 2), 5, 0, ("fixed",)),
        Segment(F(1, 2), F(1), 0, 10, ("fast",)),
    )


def test_exact_sweep_distinguishes_switches_that_round_to_the_same_float():
    n = 10**11
    switch_a = F(n, 2 * n + 1)
    switch_b = F(n + 1, 2 * n + 3)
    workflow = Workflow((
        Job("fixed", 2 * n + 1),
        Job("middle-fixed", n + 1),
        Job("middle-fast", 2 * n + 1, ("middle-fixed",), True),
        Job("fast", 4 * n + 4, target=True),
    ))
    segments = sweep(workflow)
    assert switch_a < switch_b
    assert float(switch_a) == float(switch_b)
    assert [(piece.lo, piece.hi) for piece in segments] == [
        (F(0), switch_a), (switch_a, switch_b), (switch_b, F(1)),
    ]
    verify(workflow, segments)


@pytest.mark.parametrize(("constant", "expected_path"), [(0, "fast"), (10, "fixed")])
def test_endpoint_ties_keep_only_positive_width_intervals(constant, expected_path):
    workflow = Workflow((Job("fixed", constant), Job("fast", 10, target=True)))
    (segment,) = sweep(workflow)
    assert (segment.lo, segment.hi, segment.path) == (F(0), F(1), (expected_path,))
    verify(workflow, (segment,))


def test_witness_is_independent_of_input_order_when_lines_tie():
    jobs = (Job("b", 2), Job("a", 2), Job("gate", 3, ("b", "a")))
    reordered = (replace(jobs[-1], needs=("a", "b")), jobs[1], jobs[0])
    segments = sweep(Workflow(jobs))
    assert segments == sweep(Workflow(reordered))
    assert segments[0].path == ("a", "gate")


def test_zero_work_and_no_target_are_valid():
    workflow = Workflow((Job("source", 0, target=True), Job("sink", 0, ("source",))))
    assert sweep(workflow) == (Segment(F(0), F(1), 0, 0, ("source", "sink")),)
    workflow = Workflow((Job("source", 9), Job("sink", 4, ("source",))))
    assert sweep(workflow) == (Segment(F(0), F(1), 13, 0, ("source", "sink")),)


@pytest.mark.parametrize("jobs", [
    (),
    (Job("repeated", 5), Job("repeated", 3)),
    (Job("not a job", 5),),
    (Job("", 1),),
    (Job("a" * 81, 1),),
    (Job("a", True),),
    (Job("a", -1),),
    (Job("a", 0.1),),
    (Job("a", 10**12 + 1),),
    (Job("a", 1, target=1),),
    (Job("a", 1, ("missing",)),),
    (Job("a", 1), Job("b", 1, ("a", "a"))),
    (Job("a", 1, ("a",)),),
    (Job("a", 1, ("b",)), Job("b", 1, ("a",)), Job("c", 9)),
])
def test_invalid_or_cyclic_workflows_are_rejected(jobs):
    with pytest.raises(ValueError):
        Workflow(jobs)


def test_job_limit_reports_the_actual_count_and_allowed_range():
    jobs = tuple(Job(f"shard-{index}", 1) for index in range(10_001))
    with pytest.raises(ValueError, match=r"workflow has 10,001 jobs.*1 to 10,000 jobs"):
        Workflow(jobs)


def test_deep_workflow_with_exponentially_many_paths():
    jobs = []
    parent_ids = ()
    for layer in range(1200):
        fixed, fast = f"fixed-{layer}", f"fast-{layer}"
        jobs.extend((Job(fixed, 1, parent_ids), Job(fast, 2, parent_ids, True)))
        parent_ids = (fixed, fast)
    workflow = Workflow(tuple(jobs))
    segments = sweep(workflow)
    assert [(s.lo, s.hi, s.fixed_ms, s.targeted_ms) for s in segments] == [
        (F(0), F(1, 2), 1200, 0), (F(1, 2), F(1), 0, 2400),
    ]
    assert all(len(segment.path) == 1200 for segment in segments)
    verify(workflow, segments)


def test_verify_rejects_forged_witnesses_and_incomplete_coverage():
    workflow = four_branches()
    segments = sweep(workflow)
    first, *rest = segments
    invalid = [
        (),
        (replace(first, targeted_ms=1), *rest),
        (replace(first, path=("d-base",)), *rest),
        (replace(first, path=("d-base", "c-fast", "gate")), *rest),
        (replace(first, path=("missing", "gate")), *rest),
        (replace(first, lo=F(1, 10)), *rest),
        (replace(first, hi=F(1, 4)), *rest),
        (replace(first, hi=F(0)), *rest),
        segments[:-1],
        (replace(segments[-1], lo=F(0)),),  # a real path optimal at only one endpoint
        (replace(first, hi=F(1, 6)), replace(first, lo=F(1, 6)), *rest),
    ]
    for certificate in invalid:
        with pytest.raises(ValueError):
            verify(workflow, certificate)


def test_verify_accepts_another_valid_witness_for_the_same_line():
    workflow = Workflow((Job("a", 5), Job("b", 5)))
    (segment,) = sweep(workflow)
    assert segment.path == ("a",)
    assert verify(workflow, (replace(segment, path=("b",)),)) is None
