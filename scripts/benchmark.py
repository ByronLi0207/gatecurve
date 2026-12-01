"""Measure deterministic near-capacity and many-regime workflows."""

from time import perf_counter

from gatecurve.core import Job, Workflow, sweep, verify
from gatecurve.report import make_html


def near_edge_cap():
    jobs = []
    for index in range(10_000):
        dependencies = tuple(f"j{parent}" for parent in range(max(0, index - 20), index))
        jobs.append(Job(f"j{index}", 3, dependencies, index % 3 == 0))
    return Workflow(tuple(jobs))


def long_witnesses():
    chain_size = 256
    regimes = 96
    jobs = [
        Job(f"chain-{index}", 3, (f"chain-{index - 1}",) if index else ())
        for index in range(chain_size)
    ]
    # Consecutive branch lines meet at x = i / regimes, in increasing order.
    for index in range(regimes):
        fixed = (regimes * (regimes - 1) - index * (index + 1)) // 2
        jobs.append(Job(f"fixed-{index}", fixed, (f"chain-{chain_size - 1}",)))
        jobs.append(Job(f"target-{index}", regimes * index, (f"fixed-{index}",), True))
    return Workflow(tuple(jobs))


def measure(label, workflow):
    started = perf_counter()
    certificate = sweep(workflow)
    swept = perf_counter()
    verify(workflow, certificate)
    verified = perf_counter()
    report_bytes = len(make_html(workflow, certificate, label).encode("utf-8"))
    print(label)
    print(
        f"  Jobs {len(workflow.jobs):,}  "
        f"Edges {sum(len(job.needs) for job in workflow.jobs):,}  "
        f"Regimes {len(certificate)}  "
        f"Longest witness {max(len(item.path) for item in certificate):,} jobs"
    )
    print(
        f"  Sweep {swept - started:.3f} s  "
        f"Verify {verified - swept:.3f} s  HTML {report_bytes:,} bytes"
    )


if __name__ == "__main__":
    measure("Near edge cap", near_edge_cap())
    measure("Long witnesses, many regimes", long_witnesses())
