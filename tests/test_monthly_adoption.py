"""Check an offline month of synthetic payment-release data."""

import csv
import json
import re
from collections import defaultdict
from datetime import datetime
from fractions import Fraction
from math import ceil
from pathlib import Path
from statistics import median

import pytest

from gatecurve.cli import main


EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "monthly-adoption"
TWO_SLOTS = {"f3101772020c88a4121e271afa20491be34448a9", "c65175a91f1cc8734ef2283f9bbefd442d5144f9"}
FOUR_SLOTS = {"6b48b73ff44c6ace9e8ce32af5b17af78162eeb3"}
BUILD = "Build OCI image [amd64]"
SHARDS = [f"Contract tests ({number}/4)" for number in range(1, 5)]
GATE = "Approve production rollout"
TIMES = ("Observed gate time (s)", "Modeled baseline (s)", "Scenario Cache gate time (s)",
         "Scenario Shards gate time (s)")
SAVINGS = ("Scenario Cache saving (s)", "Scenario Shards saving (s)")


def _attempt_key(row):
    return str(row["databaseId"]), str(row["attempt"])


def _instant(job, field):
    return datetime.fromisoformat(job[field].replace("Z", "+00:00"))


def _hand_calculation(attempt):
    jobs = {job["name"]: job for job in attempt["jobs"]}
    duration = {name: Fraction((_instant(job, "completedAt") - _instant(job, "startedAt")).total_seconds())
                for name, job in jobs.items()}
    left, right, third, fourth = (duration[name] for name in SHARDS)
    if attempt["headSha"] in TWO_SLOTS:
        # Shard 2 ends first, so the two slots run (1, 4) and (2, 3).
        contract = max(left + fourth, right + third)
    else:
        # All four shards can start together.
        contract = max(left, right, third, fourth)
    fixed = duration["Prepare release inputs"] + duration[GATE]
    longest_other_build = duration["Build OCI image [arm64]"]
    smoke = duration["Smoke test deployment"]
    sign = duration["Sign OCI image"]

    def model(build, tests):
        return fixed + max(build + sign, longest_other_build, tests + smoke)

    observed = (_instant(jobs[GATE], "completedAt") - _instant(jobs["Prepare release inputs"], "startedAt"))
    return (observed.total_seconds(), model(duration[BUILD], contract),
            model(duration[BUILD] * Fraction(2, 3), contract), model(duration[BUILD], contract * Fraction(4, 5)))


def _rows(section):
    rows = {}
    for line in section.splitlines():
        if line.startswith("| "):
            label, *values = (cell.strip() for cell in line.strip("|").split("|"))
            rows[label] = values
    return rows


def test_monthly_adoption_report_matches_manual_release_calculation(tmp_path, capsys):
    output = tmp_path / "month.csv"
    assert main([
        "compare-monthly", str(EXAMPLE / "list.jsonl"), "--attempt-details", str(EXAMPLE / "details.jsonl"),
        "--repository", "demo-fixtures/payment-release", "--workflow", "823101",
        "--from-date", "2026-11-01", "--through-date", "11/30/2026",
        "--workflows", str(EXAMPLE / "revisions"), "--workflow-file", "release.yml",
        "--finish-at", GATE, "--scenario", "Cache", "1.5", BUILD, "--scenario", "Shards", "1.25", *SHARDS,
        "--cache", str(EXAMPLE / "buildkit-cache.csv"), "--cache-job", BUILD,
        "--output", str(output), "--format", "markdown",
    ]) == 0
    report, stderr = capsys.readouterr()
    assert report.splitlines()[0] == f"Lowest modeled P90 by workflow group for {GATE}: Cache in 1, Shards in 1."
    assert "2026-11-01" in report and "2026-11-30" in report and "UTC" in report
    assert Path(stderr.strip().removeprefix("Saved monthly comparison: ")) == output
    assert list(tmp_path.iterdir()) == [output]
    assert output.read_bytes().startswith(b"\xef\xbb\xbf")
    with output.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    saved = [json.loads(line) for line in (EXAMPLE / "details.jsonl").read_text(encoding="utf-8").splitlines()]
    assert len(saved) == 62 and sum(len(attempt["jobs"]) for attempt in saved) == 616
    successful = {_attempt_key(attempt): attempt for attempt in saved if attempt["conclusion"] == "success"}
    assert len(rows) == 60 and {(row["Run ID"], row["Run attempt"]) for row in rows} == set(successful)

    excluded = {_attempt_key(attempt) for attempt in saved if attempt["conclusion"] == "failure"}
    tables = _rows(report)
    for run, attempt in excluded:
        assert "failure" in tables[run][1]
        assert tables[run][0] == attempt

    cache = {}
    with (EXAMPLE / "buildkit-cache.csv").open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            cache[row[" Run ID "].replace(",", ""), row[" Run Attempt "]] = {
                "true": "Yes", "false": "No", "": "Unknown",
            }[row[" Cache Hit "].lower()]

    groups = defaultdict(list)
    for row in rows:
        key = row["Run ID"], row["Run attempt"]
        attempt = successful[key]
        assert row["Commit SHA"] == attempt["headSha"]
        assert row["Run URL"] == f"{attempt['url']}/attempts/{key[1]}"
        flag = cache.get(key, "Unknown")
        assert row["Cache hit"] == flag
        times = _hand_calculation(attempt)
        savings = [times[1] - projected for projected in times[2:]]
        assert [float(row[column]) for column in TIMES + SAVINGS] == pytest.approx(
            [*times, *savings], abs=1e-6,
        )
        groups[row["Workflow group"]].append((row["Commit SHA"], flag, times, savings))

    assert sorted(len(group) for group in groups.values()) == [30, 30]
    commit_sets = {frozenset(item[0] for item in group) for group in groups.values()}
    assert commit_sets == {frozenset(TWO_SLOTS), frozenset(FOUR_SLOTS)}
    sections = re.split(r"(?m)^#{2,3} ", report)
    for group in groups.values():
        shas = {sha[:7] for sha, _, _, _ in group}
        section, = (section for section in sections
                    if "Modeled baseline" in section and all(sha in section for sha in shas))
        assert "30 attempts" in section.lower() and "UTC" in section
        heading = section.splitlines()[0]
        if len(shas) == 2:
            assert "2 slots" in heading and "2026-11-01 to 2026-11-15" in heading
        else:
            assert "4 slots" in heading and "2026-11-16 to 2026-11-30" in heading
        table = _rows(section)
        rank = ceil(0.9 * len(group)) - 1
        for label, values in zip(("Observed gate time", "Modeled baseline", "Cache", "Shards"),
                                 zip(*(item[2] for item in group))):
            assert float(table[label][0]) == pytest.approx(sorted(values)[rank], abs=0.0006)
        for flag in ("Yes", "No", "Unknown"):
            savings = [item[3] for item in group if item[1] == flag]
            count, cache_median, shard_median = table[flag]
            assert int(count) == len(savings) == 10
            assert [float(cache_median), float(shard_median)] == pytest.approx(
                [median(values) for values in zip(*savings)], abs=0.0006,
            )
