"""Exercise the spreadsheet-to-Markdown workflow through the CLI."""

import json
import subprocess
import sys
from fractions import Fraction
from itertools import combinations
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def run(*args):
    return subprocess.run(
        [sys.executable, "-m", "gatecurve", *(str(arg) for arg in args)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


def test_release_csv_markdown_matches_exhaustive_path_envelope(tmp_path):
    source = ROOT / "examples" / "release-workflow.csv"
    output = tmp_path / "release-analysis"
    result = run("analyze", source, "--format", "markdown", "--output-dir", output, "--details")
    assert result.returncode == 0, result.stderr
    assert str(output) not in result.stdout
    assert result.stdout.splitlines() == [
        "Modeled pipeline time: 1,415.5 s. Limited by: `checkout` > `build-linux` > `integration` > `publish`",
        "",
        "Target jobs: `build-linux`",
        "",
        "| Speedup of target jobs | Pipeline time | Then limited by |",
        "| --- | --- | --- |",
        "| 3x | 612.5 s | `checkout` > `security-scan` > `publish` |",
        "",
        "Beyond that the target jobs no longer matter: the pipeline stays at 612.5 s.",
    ]

    # Use the known fixture measurements, independent of CSV parsing and the sweep.
    jobs = {
        "checkout": (18250, (), False),
        "build-linux": (1204500, ("checkout",), True),
        "integration": (180000, ("build-linux",), False),
        "security-scan": (581500, ("checkout",), False),
        "lint": (55125, ("checkout",), False),
        "publish": (12750, ("integration", "security-scan", "lint"), False),
    }

    def paths_to(job_id):
        _, parents, _ = jobs[job_id]
        if not parents:
            yield (job_id,)
        for parent in parents:
            for path in paths_to(parent):
                yield (*path, job_id)

    lines = []
    for path in paths_to("publish"):
        fixed = sum(jobs[job_id][0] for job_id in path if not jobs[job_id][2])
        targeted = sum(jobs[job_id][0] for job_id in path if jobs[job_id][2])
        lines.append((fixed, targeted, path))

    points = {Fraction(0), Fraction(1)}
    for (fixed_a, target_a, _), (fixed_b, target_b, _) in combinations(lines, 2):
        if target_a != target_b:
            crossing = Fraction(fixed_b - fixed_a, target_a - target_b)
            if 0 < crossing < 1:
                points.add(crossing)

    expected = []
    ordered = sorted(points)
    for lo, hi in zip(ordered, ordered[1:]):
        midpoint = (lo + hi) / 2
        fixed, targeted, path = max(lines, key=lambda line: line[0] + midpoint * line[1])
        if expected and expected[-1]["path"] == list(path):
            expected[-1]["hi"] = str(hi)
        else:
            expected.append({
                "lo": str(lo), "hi": str(hi), "fixed_ms": fixed,
                "targeted_ms": targeted, "path": list(path),
            })

    generation = json.loads((output / "current.json").read_text(encoding="utf-8"))["generation"]
    certificate = json.loads((output / generation / "certificate.json").read_text(encoding="utf-8"))
    assert certificate["segments"] == expected
    switch = Fraction(expected[-1]["lo"])
    assert 1 / switch == 3
    assert max(fixed + targeted for fixed, targeted, _ in lines) == 1415500
    assert max(fixed for fixed, _, _ in lines) == 612500
    assert max(fixed + switch * targeted for fixed, targeted, _ in lines) == 612500
    verified = run("verify", "--output-dir", output, "--check-report")
    assert verified.returncode == 0, verified.stderr
    assert "Verified 2 segments" in verified.stdout


def test_markdown_distinguishes_nearby_switches_and_preserves_exact_time(tmp_path):
    source = tmp_path / "nearby.csv"
    source.write_text(
        "id,duration_s,needs,target\n"
        "fixed,200000000.001,,false\n"
        "middle-base,100000000.001,,false\n"
        "middle-fast,200000000.001,middle-base,true\n"
        "fast,400000000.004,,true\n",
        encoding="utf-8",
    )
    result = run("analyze", source, "--format", "markdown", "--output-dir", tmp_path / "out", "--details")
    assert result.returncode == 0, result.stderr

    # The baseline branch and the middle branch meet at (n + 1) / (2n + 3).
    # The middle and fixed branches meet at n / (2n + 1).
    n = 10**11
    first = Fraction(2 * n + 3, n + 1)
    second = Fraction(2 * n + 1, n)
    duration = Fraction(4 * n + 4, 1000) / first
    assert float(first) == float(second)
    switch_rows = [line for line in result.stdout.splitlines() if "x | " in line]
    assert switch_rows == [
        f"| {first}x | {duration} s | `middle-base` > `middle-fast` |",
        f"| {second}x | 200,000,000.001 s | `fixed` |",
    ]
