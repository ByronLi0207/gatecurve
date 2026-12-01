from fractions import Fraction

from gatecurve.core import sweep, verify
from scripts.benchmark import long_witnesses, near_edge_cap


def test_near_edge_cap_benchmark_has_the_expected_workload():
    workflow = near_edge_cap()
    assert len(workflow.jobs) == 10_000
    assert sum(len(job.needs) for job in workflow.jobs) == 199_790

    segments = sweep(workflow)
    (segment,) = segments
    assert (segment.lo, segment.hi) == (Fraction(0), Fraction(1))
    assert (segment.fixed_ms, segment.targeted_ms) == (19_998, 10_002)
    assert len(segment.path) == 10_000
    verify(workflow, segments)


def test_long_witness_benchmark_covers_each_expected_fraction():
    workflow = long_witnesses()
    assert len(workflow.jobs) == 448
    assert sum(len(job.needs) for job in workflow.jobs) == 447
    segments = sweep(workflow)
    expected_intervals = [
        (Fraction(index, 96), Fraction(index + 1, 96)) for index in range(96)
    ]
    assert [(segment.lo, segment.hi) for segment in segments] == expected_intervals
    for index, segment in enumerate(segments):
        assert len(segment.path) == 258
        assert segment.path[-2:] == (f"fixed-{index}", f"target-{index}")
    verify(workflow, segments)
