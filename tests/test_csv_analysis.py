"""Exercise the spreadsheet-to-Markdown workflow through the CLI."""

import json
import re
import shlex
import shutil
import subprocess
import sys
from fractions import Fraction
from itertools import combinations
from pathlib import Path

import pytest

from gatecurve.cli import main


ROOT = Path(__file__).resolve().parents[1]


def run(*args):
    return subprocess.run(
        [sys.executable, "-m", "gatecurve", *(str(arg) for arg in args)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize(("task", "summary", "outputs"), [
    ("Try the demo", "Modeled pipeline time: 350 s.", ("build/demo/report.html",)),
    ("Analyze timings", "Modeled pipeline time: 1,415.5 s.", ("out/report.html",)),
    (
        "Compare release runs",
        "Lower modeled P90 for release-gate: Cache at 947 s",
        ("weekly.csv",),
    ),
    (
        "Replay the Black run",
        "Modeled pipeline time: 291 s.",
        ("build/black-input/workflow.json", "build/black-input/provenance.json", "build/black/report.html"),
    ),
])
def test_readme_more_commands_run(task, summary, outputs, tmp_path, monkeypatch, capsys):
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    row = next(line for line in readme.splitlines() if line.startswith(f"| [{task}]("))
    if task == "Analyze timings":
        source = re.search(r"\]\(([^)]+\.csv)\)", row)
        assert source is not None, "Link the input CSV in the same row as the command."
        shutil.copyfile(ROOT / source[1], tmp_path / "release-workflow.csv")
    elif task in {"Compare release runs", "Replay the Black run"}:
        shutil.copytree(ROOT / "examples", tmp_path / "examples")

    monkeypatch.chdir(tmp_path)
    for step in row.split("`")[1].split(" && "):
        command, *args = shlex.split(step)
        assert command == "gatecurve"
        assert main(args) == 0
    assert summary in capsys.readouterr().out
    for output in outputs:
        assert (tmp_path / output).is_file()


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


def test_csv_speedup_to_release_gate_accepts_spreadsheet_export(tmp_path):
    source = tmp_path / "release.CSV"
    content = (
        "\ufeff ID , Duration_S , Needs , TARGET , Team \r\n"
        "checkout,20,,false,Platform\r\n"
        "\r\n"
        'compile,"1,200.5",checkout,TRUE,Build\r\n'
        "package,90,compile,false,Build\r\n"
        'signing-check,"1,080.75",checkout,false,Release\r\n'
        "release-gate,15,package;signing-check,false,Release\r\n"
        'nightly-scan,"1,820",checkout,false,Security\r\n'
    )
    source.write_bytes(content.encode("utf-8"))
    result = run(
        "analyze", source, "--speedup", "1.25", "--finish-at", "release-gate",
        "--format", "markdown", "--output-dir", tmp_path / "out",
    )
    assert result.returncode == 0, result.stderr

    # Compare the two dependency chains by hand. Their finish times move from
    # 1,325.5 and 1,115.75 s at baseline to 1,085.4 and 1,115.75 s at 1.25x.
    summary = result.stdout.splitlines()[0]
    assert "1.25x" in summary
    assert "1,115.75 s" in summary
    assert "209.75 s" in summary
    assert "`checkout` > `signing-check` > `release-gate`" in summary
    assert "1,325.5 s" in result.stdout
    assert "nightly-scan" not in result.stdout


@pytest.mark.parametrize(("duration", "half"), [
    ("1,250", "625"),
    ("12,480", "6,240"),
    ("1,250.5", "625.25"),
    ("+1,250", "625"),
])
def test_csv_speedup_reads_thousands_grouping(tmp_path, duration, half):
    source = tmp_path / "local.csv"
    source.write_text(f'id,duration_s,needs,target\nbuild,"{duration}",,true\n', encoding="utf-8")
    output = tmp_path / "local"

    result = run("analyze", source, "--speedup", "2", "--output-dir", output)

    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    assert result.stdout.splitlines()[0] == f"At 2x speedup: {half} s, saving {half} s. Limited by: build"
    assert (output / "report.html").is_file()


@pytest.mark.parametrize(
    ("bad_duration", "hint"),
    [
        ("", "Enter nonnegative seconds"),
        ("slow", "expected nonnegative decimal seconds"),
        ('"0,125"', "Use a decimal point"),
        ('"01,250.5"', "no leading zero"),
        ('"1,25"', "three digits in each later group"),
        ('"12,34,567"', "three digits in each later group"),
        ('"1,2500"', "three digits in each later group"),
        ('"-1,250"', "seconds must be between 0 and"),
    ],
)
def test_csv_speedup_reports_duration_cell_to_fix(tmp_path, bad_duration, hint):
    source = tmp_path / "release.csv"
    content = (
        "\ufeff ID , Duration_S , Needs , TARGET \r\n"
        "\r\n"
        f"build,{bad_duration},,true\r\n"
        "required-test,20,build,false\r\n"
    )
    source.write_bytes(content.encode("utf-8"))
    output = tmp_path / "out"
    result = run("analyze", source, "--speedup", "1.25", "--finish-at", "required-test", "--output-dir", output)

    assert result.returncode == 2
    assert f"{source}: line 3, column 'duration_s'" in result.stderr
    assert hint in result.stderr
    assert not output.exists()
