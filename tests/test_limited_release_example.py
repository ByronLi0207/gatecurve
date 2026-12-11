"""Verify the limited release example against its two-slot timing formula."""

import csv
import json
from datetime import datetime
from pathlib import Path

import pytest

from gatecurve.cli import main


EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "limited-release"
SHARDS = tuple(f"Integration ({number}/4)" for number in range(1, 5))
IMAGE = "Build image (amd64)"
GATE = "Promote gate"


def _time(timestamp):
    return datetime.fromisoformat(timestamp.replace("Z", "+00:00"))


def _expected_times(attempt):
    jobs = {job["name"]: job for job in attempt["jobs"]}
    durations = {
        name: (_time(job["completedAt"]) - _time(job["startedAt"])).total_seconds()
        for name, job in jobs.items()
    }
    starts = [jobs[name]["startedAt"] for name in SHARDS]
    assert starts == sorted(starts)
    first, second, third, fourth = (durations[name] for name in SHARDS)
    # Shards 1 and 2 start together in the model. Shard 2 frees its slot
    # first, so it is followed by 3. Shard 1 finishes before 3 and starts 4.
    assert second < first < second + third
    shard_time = max(first + fourth, second + third)
    serial = durations["Prepare"] + durations[GATE]
    smoke = durations["Package smoke"]
    image = durations[IMAGE]
    check = durations["Check image"]
    arm = durations["Build image (arm64)"]
    return (
        serial + max(image + check, arm, smoke + shard_time),
        serial + max(image / 1.5 + check, arm, smoke + shard_time),
        serial + max(image + check, arm, smoke + shard_time / 1.25),
    )


def test_limited_release_example(tmp_path, capsys):
    source = EXAMPLE / "runs.jsonl"
    assert main([
        "prepare-runs", str(source), "--workflow", str(EXAMPLE / "release.yml"),
        "--cache", str(EXAMPLE / "cache.csv"), "--output-dir", str(tmp_path),
    ]) == 0
    assert capsys.readouterr().out.startswith("Prepared 360 job rows from 36 run attempts.")

    output = tmp_path / "month.csv"
    compare = [
        "compare-runs", str(tmp_path / "jobs.csv"), "--needs", str(tmp_path / "release-needs.json"),
        "--finish-at", GATE, "--scenario", "Cache", "1.5", IMAGE, "--scenario", "Shards", "1.25", *SHARDS,
        "--cache-job", IMAGE, "--output", str(output), "--format", "markdown",
    ]
    assert main(compare) == 0
    stdout, stderr = capsys.readouterr()
    assert Path(stderr.strip().split(": ", 1)[1]) == output
    assert "- At most 2 in parallel: " + ", ".join(SHARDS) + "." in stdout
    inferred_csv = output.read_bytes()
    assert main(compare + ["--max-parallel", "2", *SHARDS]) == 0
    assert capsys.readouterr().out == stdout
    assert output.read_bytes() == inferred_csv

    with source.open(encoding="utf-8") as stream:
        attempts = [json.loads(line) for line in stream if line.strip()]
    assert output.read_bytes().startswith(b"\xef\xbb\xbf")
    with output.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        rows = list(reader)
    assert reader.fieldnames == [
        "Run ID", "Run attempt", "Run URL", "Cache hit", "Lower gate time", "Observed gate time (s)",
        "Modeled baseline (s)", "Scenario Cache gate time (s)", "Scenario Shards gate time (s)",
    ]
    assert [(row["Run ID"], row["Run attempt"]) for row in rows] == [
        (str(attempt["databaseId"]), str(attempt["attempt"])) for attempt in attempts
    ]
    assert [row["Cache hit"] for row in rows].count("No") == 12
    assert [row["Cache hit"] for row in rows].count("Yes") == 24

    expected = [_expected_times(attempt) for attempt in attempts]
    for row, attempt, timings in zip(rows, attempts, expected):
        actual = (
            float(row["Modeled baseline (s)"]), float(row["Scenario Cache gate time (s)"]),
            float(row["Scenario Shards gate time (s)"]),
        )
        assert actual == pytest.approx(timings, abs=0.000001)
        assert row["Run URL"] == f"{attempt['url']}/attempts/{attempt['attempt']}"

    # The 90th percentile by nearest rank is the 33rd value out of 36.
    p90 = tuple(sorted(values)[32] for values in zip(*expected))
    assert p90 == pytest.approx((384, 384, 344))
    assert "Shards at 344 s (down 40 s from 384 s)" in stdout.splitlines()[0]
    assert "| Observed gate time | 406 |" in stdout
    assert "| Modeled baseline | 384 |" in stdout
    assert "| Cache | 384 | 0 |" in stdout
    assert "| Shards | 344 | 40 |" in stdout

    assert main(compare + ["--max-parallel", "4", *SHARDS]) == 0
    overridden = capsys.readouterr().out
    assert "- At most 4 in parallel: " + ", ".join(SHARDS) + "." in overridden
    assert "Cache at 246.667 s (down 97.333 s from 344 s)" in overridden.splitlines()[0]
