"""Check limited comparisons against hand-calculated slot schedules."""

import csv
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from gatecurve.cli import main


def _comparison(tmp_path, needs, runs):
    source = tmp_path / "release jobs.csv"
    graph = tmp_path / "release-needs.json"
    output = tmp_path / "release.csv"
    graph.write_text(json.dumps(needs), encoding="utf-8")
    start = datetime(2026, 11, 13, 10, tzinfo=timezone.utc)
    with source.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow([
            " Run ID ", "Run_Attempt", " JOB NAME", "Started At UTC", "Completed_at_utc", " WALL SECONDS ",
        ])
        for attempt, jobs in enumerate(runs, start=1):
            for name, offset, seconds in jobs:
                first = start + timedelta(seconds=offset)
                last = first + timedelta(seconds=seconds)
                stamp = first.strftime("%m/%d/%Y %H:%M:%S") if name == "Prepare" else first.isoformat()
                writer.writerow(["000137", attempt, name, stamp, last.isoformat(), f"{seconds:,}"])
            writer.writerow([])
    return output, [
        "compare-runs", str(source), "--needs", str(graph), "--finish-at", "Promote", "--output", str(output),
    ]


def _rows(output):
    with output.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def test_capped_run_keeps_original_keys_and_replays_recorded_ties(tmp_path, capsys):
    needs = {
        "C Tests": [], "B Compile": ["Prepare"], "A Auxiliary": [], "Prepare": [],
        "Sign": ["B Compile"], "Promote": ["C Tests", "Sign"], "Publish docs": ["Promote"],
    }
    first = [
        ("Prepare", 0, 1.25), ("C Tests", 5, 6), ("B Compile", 4, 8.5), ("A Auxiliary", 5, 4.25),
        ("Sign", 12.5, 5), ("Promote", 17.5, 0.5), ("Publish docs", 18, 1250),
    ]
    second = [
        ("Prepare", 0, 1.25), ("C Tests", 5, 0), ("B Compile", 4, 0), ("A Auxiliary", 5, 4.25),
        ("Sign", 4, 5), ("Promote", 9, 0.5), ("Publish docs", 9.5, 1250),
    ]
    output, args = _comparison(tmp_path, needs, [first, second])
    assert main(args + [
        "--scenario", "=Compile", "2", "B Compile", "--scenario", "Shards", "2", "C Tests",
        "--max-parallel", "1", "C Tests", "B Compile", "A Auxiliary",
    ]) == 0
    stdout, stderr = capsys.readouterr()
    assert not stderr
    conclusion, saved, *_ = stdout.splitlines()
    assert "=Compile at 15 s" in conclusion
    assert Path(saved.split(": ", 1)[1]) == output
    assert output.read_bytes().startswith(b"\xef\xbb\xbf")
    rows = _rows(output)
    assert [(row["Run ID"], row["Run attempt"]) for row in rows] == [("000137", "1"), ("000137", "2")]
    assert [row["Lower gate time"] for row in rows] == ["'=Compile", "Tie"]
    assert {"Cache hit", "Workflow name", "Run URL"}.isdisjoint(rows[0])
    columns = [
        "Observed gate time (s)", "Modeled baseline (s)", "Scenario =Compile gate time (s)",
        "Scenario Shards gate time (s)",
    ]
    # A Auxiliary wins the recorded start tie with C Tests and takes 4.25 s.
    # B Compile then runs before C Tests. The gate follows the longer of
    # C Tests and B Compile plus Sign, with another 0.5 s for Promote.
    for row, expected in zip(rows, [(18, 19.25, 15, 18.25), (9.5, 9.75, 9.75, 9.75)]):
        assert [float(row[column]) for column in columns] == pytest.approx(expected)


def test_simultaneous_finishes_and_separate_groups(tmp_path):
    needs = {
        "A Slot check": [], "Gate check": [], "Bootstrap": [], "Other check": ["Bootstrap"],
        "Runner tidy": [], "Ship": ["Gate check"], "Promote": ["Ship"],
    }
    jobs = [
        ("A Slot check", 0, 4), ("Gate check", 24, 2), ("Bootstrap", 0, 4),
        ("Other check", 4, 20), ("Runner tidy", 0, 9), ("Ship", 26, 3), ("Promote", 29, 0),
    ]
    output, args = _comparison(tmp_path, needs, [jobs])
    assert main(args + [
        "--scenario", "Early", "2", "A Slot check", "--scenario", "Split", "2", "Other check",
        "--max-parallel", "1", "A Slot check", "Gate check", "Other check",
        "--max-parallel", "1", "Runner tidy", "Ship",
    ]) == 0
    row, = _rows(output)
    # At 4 s the first slot frees and Other check becomes ready. It has the
    # earlier recorded start, so it runs through 24 s, followed by 2 + 3 s.
    assert float(row["Modeled baseline (s)"]) == pytest.approx(29)
    # Shortening Other check moves the last two jobs earlier by 10 s.
    assert float(row["Scenario Split gate time (s)"]) == pytest.approx(19)
    # An early slot lets Gate check finish at 4 s. Ship still waits for the
    # separate Runner tidy slot to free at 9 s.
    assert float(row["Scenario Early gate time (s)"]) == pytest.approx(12)
    assert row["Lower gate time"] == "Early"


def test_faster_dependency_can_delay_the_gate(tmp_path, capsys):
    needs = {
        "A Slot check": [], "Gate check": [], "Bootstrap": [],
        "Other check": ["Bootstrap"], "Promote": ["Gate check"],
    }
    jobs = [
        ("A Slot check", 0, 4), ("Gate check", 25, 2), ("Bootstrap", 0, 5),
        ("Other check", 5, 20), ("Promote", 27, 0),
    ]
    output, args = _comparison(tmp_path, needs, [jobs])
    options = args + [
        "--scenario", "Faster", "2", "Bootstrap", "--scenario", "Fastest", "5", "Bootstrap",
        "--max-parallel", "1", "A Slot check", "Gate check", "Other check",
    ]
    assert main(options) == 0
    row, = _rows(output)
    # The ordinary gate runs at 4–6 s. Both speedups make Other check ready
    # before 4 s, so it wins the slot and moves the gate to 24–26 s.
    assert float(row["Modeled baseline (s)"]) == pytest.approx(6)
    assert float(row["Scenario Faster gate time (s)"]) == pytest.approx(26)
    assert float(row["Scenario Fastest gate time (s)"]) == pytest.approx(26)
    conclusion = capsys.readouterr().out.splitlines()[0]
    assert "Neither scenario lowers" in conclusion
    assert "baseline 6 s, best scenario 26 s" in conclusion
    assert main(options + ["--format", "markdown"]) == 0
    stdout, stderr = capsys.readouterr()
    assert stdout.startswith(conclusion)
    assert "| Faster | 26 | -20 |" in stdout
    assert "| Fastest | 26 | -20 |" in stdout
    assert Path(stderr.strip().split(": ", 1)[1]) == output


@pytest.mark.parametrize(("limits", "message"), [
    (["0", "Prepare"], r"positive|at least 1"),
    (["1.5", "Prepare"], r"whole number|integer"),
    (["2"], r"job|usage"),
    (["1", "Typo"], r"Typo"),
    (["1", "Prepare", "Prepare"], r"repeat|once|duplicate"),
    (["1", "Prepare", "--max-parallel", "1", "Prepare"], r"repeat|once|duplicate|group"),
])
def test_invalid_cap_preserves_previous_output(tmp_path, capsys, limits, message):
    output, args = _comparison(tmp_path, {"Prepare": [], "Promote": ["Prepare"]}, [[
        ("Prepare", 0, 4), ("Promote", 4, 0),
    ]])
    original = b"previous comparison\n"
    output.write_bytes(original)
    assert main(args + [
        "--scenario", "Build", "2", "Prepare", "--scenario", "Deploy", "2", "Promote",
        "--max-parallel", *limits,
    ]) == 2
    error = capsys.readouterr().err
    assert "--max-parallel" in error
    assert re.search(message, error, flags=re.IGNORECASE)
    assert output.read_bytes() == original


def test_legacy_map_can_use_metadata_field_names_as_jobs(tmp_path):
    needs = {"needs": [], "max_parallel": ["needs"], "Promote": ["max_parallel"]}
    output, args = _comparison(tmp_path, needs, [[
        ("needs", 0, 5), ("max_parallel", 5, 8), ("Promote", 13, 1),
    ]])
    assert main(args + ["--scenario", "Concept", "2", "needs", "--scenario", "Build", "2", "max_parallel"]) == 0
    row, = _rows(output)
    assert float(row["Modeled baseline (s)"]) == pytest.approx(14)
    assert float(row["Scenario Build saving (s)"]) == pytest.approx(4)


def test_invalid_saved_group_names_the_file_and_preserves_output(tmp_path, capsys):
    definition = {"needs": {"Prepare": [], "Promote": ["Prepare"]},
                  "max_parallel": [{"limit": 2, "jobs": ["Typo"]}]}
    output, args = _comparison(tmp_path, definition, [[("Prepare", 0, 4), ("Promote", 4, 1)]])
    output.write_bytes(b"previous comparison\n")
    assert main(args + ["--scenario", "Build", "2", "Prepare", "--scenario", "Deploy", "2", "Promote"]) == 2
    error = capsys.readouterr().err
    assert "release-needs.json: max_parallel group 1" in error
    assert "unknown or repeated job 'Typo'" in error
    assert output.read_bytes() == b"previous comparison\n"
