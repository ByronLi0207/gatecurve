"""Measure deterministic near-capacity and many-regime workflows."""

import argparse
from pathlib import Path
from time import perf_counter
import tracemalloc

from gatecurve.core import Job, Workflow, sweep, verify
from gatecurve.report import make_html


def near_edge_cap():
    jobs = []
    for index in range(10_000):
        dependencies = tuple(f"j{parent}" for parent in range(max(0, index - 20), index))
        jobs.append(Job(f"j{index}", 3, dependencies, index % 3 == 0))
    return Workflow(tuple(jobs))


def long_witnesses(chain_size=256, regimes=96):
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


def large_workflow():
    return long_witnesses(chain_size=9000, regimes=24)


def measure(label, build):
    tracemalloc.start()
    try:
        started = perf_counter()
        workflow = build()
        constructed = perf_counter()
        certificate = sweep(workflow)
        swept = perf_counter()
        verify(workflow, certificate)
        verified = perf_counter()
        report_bytes = len(make_html(workflow, certificate, label).encode("utf-8"))
        rendered = perf_counter()
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    print(label)
    print(
        f"  Jobs {len(workflow.jobs):,}  "
        f"Edges {sum(len(job.needs) for job in workflow.jobs):,}  "
        f"Regimes {len(certificate)}  "
        f"Longest witness {max(len(item.path) for item in certificate):,} jobs"
    )
    print(
        f"  Construct {constructed - started:.3f} s  "
        f"Sweep {swept - constructed:.3f} s  Verify {verified - swept:.3f} s  "
        f"Render {rendered - verified:.3f} s"
    )
    print(f"  Traced Python peak {peak / (1024 ** 2):.2f} MiB  HTML {report_bytes:,} bytes")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    reports = parser.add_mutually_exclusive_group()
    reports.add_argument("--near-cap-report", type=Path, help="write the near-cap browser fixture")
    reports.add_argument("--large-multi-report", type=Path, help="write the large multi-regime browser fixture")
    arguments = parser.parse_args()
    output = arguments.near_cap_report or arguments.large_multi_report
    if output is not None:
        if arguments.near_cap_report:
            title, workflow = "Near edge cap", near_edge_cap()
        else:
            title, workflow = "Large graph, many regimes", large_workflow()
        segments = sweep(workflow)
        verify(workflow, segments)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(make_html(workflow, segments, title), encoding="utf-8")
        return

    measure("Near edge cap", near_edge_cap)
    measure("Long witnesses, many regimes", long_witnesses)
    measure("Large graph, many regimes", large_workflow)


if __name__ == "__main__":
    main()
