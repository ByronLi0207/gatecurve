"""Measure deterministic near-capacity and many-regime workflows."""

import argparse
from pathlib import Path
from time import perf_counter
import tracemalloc
import subprocess
import sys
from tempfile import TemporaryDirectory

from gatecurve.core import Job, Workflow, sweep, verify
from gatecurve.report import make_html
from gatecurve.formats import json_text, workflow_data


def near_edge_cap():
    jobs = []
    for index in range(10_000):
        dependencies = tuple(f"j{parent}" for parent in range(max(0, index - 20), index))
        jobs.append(Job(f"j{index}", 3, dependencies, index % 3 == 0))
    return Workflow(tuple(jobs))


def long_witnesses(chain_size=256, regimes=96, lookback=1):
    jobs = [
        Job(f"chain-{index}", 3, tuple(f"chain-{prior}" for prior in range(max(0, index - lookback), index)))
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


def measure_cli(directory: Path):
    directory.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=directory) as temp:
        workspace = Path(temp)
        output = workspace / "output"
        source = workspace / "workflow.json"
        workflow = long_witnesses(chain_size=9000, regimes=24, lookback=20)
        source.write_text(json_text(workflow_data(workflow)), encoding="utf-8")
        started = perf_counter()
        subprocess.run([sys.executable, "-m", "gatecurve", "analyze", str(source),
                        "--output-dir", str(output)], check=True, capture_output=True)
        elapsed = perf_counter() - started
        size = sum(path.stat().st_size for path in output.rglob("*") if path.is_file())
        edges = sum(len(job.needs) for job in workflow.jobs)
        certificate_bytes = (output / "certificate.json").stat().st_size
        print(f"CLI workload: {len(workflow.jobs):,} jobs, {edges:,} edges, 24 regimes")
        print(f"  Analyze {elapsed:.3f} s  Certificate {certificate_bytes:,} bytes  Output {size:,} bytes")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    reports = parser.add_mutually_exclusive_group()
    reports.add_argument("--near-cap-report", type=Path, help="write the near-cap browser fixture")
    reports.add_argument("--large-multi-report", type=Path, help="write the large multi-regime browser fixture")
    reports.add_argument("--many-regime-report", type=Path, help="write the 96-regime browser fixture")
    reports.add_argument("--cli-scale", type=Path, help="measure CLI analysis under a temporary directory here")
    arguments = parser.parse_args()
    if arguments.cli_scale is not None:
        measure_cli(arguments.cli_scale)
        return
    output = arguments.near_cap_report or arguments.large_multi_report or arguments.many_regime_report
    if output is not None:
        if arguments.near_cap_report:
            title, workflow = "Near edge cap", near_edge_cap()
        elif arguments.large_multi_report:
            title, workflow = "Large graph, many regimes", large_workflow()
        else:
            title, workflow = "Long witnesses, many regimes", long_witnesses()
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
