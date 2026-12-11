"""Exercise grouped release comparisons using only local Actions exports."""

import csv
import json
from datetime import datetime, timedelta, timezone
from hashlib import sha1, sha256
from math import ceil
from pathlib import Path, PureWindowsPath
from shutil import copytree

import pytest

from gatecurve.cli import main
from gatecurve.monthly_runs import compare_monthly


EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "monthly-handoff"
BUILD = "Build container (amd64)"
GATE = "Promote production"
SHARDS = [f"Integration ({index}/4)" for index in range(1, 5)]
OPT_CACHE = "Scenario Cache gate time (s)"
OPT_SHARDS = "Scenario Shards gate time (s)"
SAVING = "Scenario Cache saving (s)"
BASELINE = "Modeled baseline (s)"
OBSERVED = "Observed gate time (s)"


def _arguments(runs, revisions, output):
    return [
        "compare-monthly", str(runs), "--workflows", str(revisions), "--workflow-file", "release.yml",
        "--finish-at", GATE, "--scenario", "Cache", "1.5", BUILD, "--scenario", "Shards", "1.25", *SHARDS,
        "--output", str(output),
    ]


def _read_runs(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8-sig").splitlines() if line.strip()]


def _write_runs(path, records):
    path.write_text("\n\n".join(map(json.dumps, records)) + "\n", encoding="utf-8-sig")


def _read_report(path):
    assert path.read_bytes().startswith(b"\xef\xbb\xbf")
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def _p90(rows, column):
    values = sorted(float(row[column]) for row in rows)
    return values[ceil(0.9 * len(rows)) - 1]


def _revisions_with_two_slot_value(tmp_path, value):
    revisions = copytree(EXAMPLE / "revisions", tmp_path / "revisions")
    for workflow in revisions.glob("*/release.yml"):
        source = workflow.read_text(encoding="utf-8")
        if "max-parallel: 2" in source:
            workflow.write_text(source.replace("max-parallel: 2", f"max-parallel: {value}"), encoding="utf-8")
    return revisions


def test_monthly_can_include_attempt_timestamps_for_charting(tmp_path):
    output = tmp_path / "month.csv"
    args = _arguments(EXAMPLE / "runs.jsonl", EXAMPLE / "revisions", output)
    assert main(args) == 0
    default_rows = _read_report(output)

    assert main([*args, "--include-timestamps"]) == 0
    timed_rows = _read_report(output)
    assert timed_rows[0]["First job start (UTC)"] == "2026-11-03T14:30:00Z"
    assert timed_rows[0]["Gate finish (UTC)"] == "2026-11-03T14:34:13Z"
    shared_columns = [{key: row[key] for key in default_rows[0]} for row in timed_rows]
    assert shared_columns == default_rows


def test_monthly_timestamps_keep_fractional_utc_across_local_midnight(tmp_path):
    first = _read_runs(EXAMPLE / "runs.jsonl")[0]
    origin = datetime(2026, 11, 3, 14, 30, tzinfo=timezone.utc)
    local = timezone(timedelta(hours=14))
    local_start = datetime(2026, 12, 11, 0, 0, 2, 125000, tzinfo=local)
    for job in first["jobs"]:
        for field in ("startedAt", "completedAt"):
            original = datetime.fromisoformat(job[field].replace("Z", "+00:00"))
            job[field] = (local_start + (original - origin)).isoformat(timespec="milliseconds")
    first["jobs"].append({
        "databaseId": 9, "name": "Runner accounting", "conclusion": "success",
        "startedAt": "2026-12-11T00:00:00.125+14:00", "completedAt": "2026-12-11T00:05:00.125+14:00",
    })
    revisions = copytree(EXAMPLE / "revisions", tmp_path / "revisions")
    workflow = revisions / first["headSha"] / "release.yml"
    text = workflow.read_text(encoding="utf-8")
    text += (
        "  accounting:\n"
        "    name: Runner accounting\n"
        "    runs-on: ubuntu-latest\n"
        "    steps:\n"
        '      - run: echo "Record usage"\n'
    )
    workflow.write_bytes(text.replace("\n", "\r\n").encode("utf-8-sig"))
    source = tmp_path / "runs.jsonl"
    source.write_bytes((json.dumps(first) + "\r\n").encode("utf-8-sig"))
    output = tmp_path / "month.csv"

    assert main([*_arguments(source, revisions, output), "--include-timestamps"]) == 0
    row, = _read_report(output)
    assert row["First job start (UTC)"] == "2026-12-10T10:00:00.125000Z"
    assert row["Gate finish (UTC)"] == "2026-12-10T10:04:15.125000Z"
    assert row[OBSERVED] == "255"


@pytest.mark.parametrize("completion", [None, "9999-12-31T23:59:59-14:00"], ids=["missing", "utc-overflow"])
def test_monthly_invalid_gate_timestamp_preserves_existing_csv(completion, tmp_path, capsys):
    run = _read_runs(EXAMPLE / "runs.jsonl")[0]
    gate = next(job for job in run["jobs"] if job["name"] == GATE)
    gate["completedAt"] = completion
    source = tmp_path / "runs.jsonl"
    source.write_text(json.dumps(run), encoding="utf-8")
    output = tmp_path / "month.csv"
    output.write_bytes(b"Previously checked report\r\n")

    assert main([*_arguments(source, EXAMPLE / "revisions", output), "--include-timestamps"]) == 2
    assert "column 'jobs[10].completedAt'" in capsys.readouterr().err
    assert output.read_bytes() == b"Previously checked report\r\n"


def test_monthly_example_keeps_original_attempts_and_both_workflow_groups(tmp_path, capsys):
    output = tmp_path / "month.csv"
    revisions = EXAMPLE / "revisions"
    args = _arguments(EXAMPLE / "runs.jsonl", revisions, output)
    assert main([*args, "--cache", str(EXAMPLE / "cache.csv"), "--cache-job", BUILD, "--format", "markdown"]) == 0
    stdout, stderr = capsys.readouterr()
    assert stdout.splitlines()[0] == (
        "Lowest modeled P90 by workflow group for Promote production: Cache in 1, Shards in 1."
    )
    assert "Compared 6 attempts across 3 commits and 2 workflow groups." in stdout
    assert "At most 2 in parallel" in stdout and "At most 4 in parallel" in stdout
    assert Path(stderr.strip().removeprefix("Saved monthly comparison: ")) == output
    assert list(tmp_path.iterdir()) == [output]

    original = {(str(row["databaseId"]), str(row["attempt"])): row for row in _read_runs(EXAMPLE / "runs.jsonl")}
    runs = _read_report(output)
    assert list(runs[0]) == [
        "Workflow group", "Commit SHA", "Run ID", "Run attempt", "Run URL", "Cache hit", OBSERVED, BASELINE,
        OPT_CACHE, SAVING, OPT_SHARDS, "Scenario Shards saving (s)",
    ]
    assert {(row["Run ID"], row["Run attempt"]) for row in runs} == set(original)
    two_slots, four_slots = [], []
    for row in runs:
        key = row["Run ID"], row["Run attempt"]
        assert row["Commit SHA"] == original[key]["headSha"]
        assert row["Run URL"] == original[key]["url"] + f"/attempts/{key[1]}"
        yaml = (revisions / row["Commit SHA"] / "release.yml").read_bytes()
        assert f"`{row['Commit SHA'][:8]}`" in stdout
        assert sha256(yaml).hexdigest() not in stdout
        (two_slots if b"max-parallel: 2" in yaml else four_slots).append(row)
    assert {row["Cache hit"] for row in runs} == {"Yes", "No", "Unknown"}
    two_group = {row["Workflow group"] for row in two_slots}
    four_group = {row["Workflow group"] for row in four_slots}
    assert len(two_group) == len(four_group) == 1 and two_group != four_group

    # Under two slots the slowest shard pair takes 204 s. The 25 s prepare,
    # 20 s smoke, and 12 s gate make the baseline 261 s. Faster shards leave
    # the 175 s amd64 build and 20 s verification as the slowest projection.
    assert _p90(two_slots, BASELINE) == 204 + 25 + 20 + 12
    assert _p90(two_slots, OPT_SHARDS) == 175 + 20 + 25 + 12
    # Under four slots the 260 s amd64 build determines both P90s.
    assert _p90(four_slots, BASELINE) == 260 + 20 + 25 + 12
    assert _p90(four_slots, OPT_CACHE) == pytest.approx(260 / 1.5 + 20 + 25 + 12, abs=1e-6)

    assert main([*args, "--max-parallel", "2", *SHARDS]) == 0
    text, stderr = capsys.readouterr()
    assert not stderr
    assert Path(text.splitlines()[1].removeprefix("Saved monthly comparison: ")) == output
    assert text.count("At most 2 in parallel") == 2
    assert "At most 4 in parallel" not in text


@pytest.mark.parametrize("value", ["'2'", "${{ fromJSON('2') }}"], ids=["quoted", "from-json"])
def test_monthly_uses_constant_max_parallel_values(tmp_path, capsys, value):
    revisions = _revisions_with_two_slot_value(tmp_path, value)
    output = tmp_path / "month.csv"

    assert main(_arguments(EXAMPLE / "runs.jsonl", revisions, output)) == 0

    stdout, stderr = capsys.readouterr()
    assert not stderr
    assert "Cache in 1, Shards in 1" in stdout
    assert "At most 2 in parallel" in stdout and "At most 4 in parallel" in stdout
    rows = [row for row in _read_report(output)
            if f"max-parallel: {value}" in (revisions / row["Commit SHA"] / "release.yml").read_text(encoding="utf-8")]
    assert _p90(rows, BASELINE) == 261


def test_monthly_groups_quoted_and_integer_max_parallel(tmp_path, capsys):
    runs = EXAMPLE / "runs.jsonl"
    first, second, *_ = _read_runs(runs)
    revisions = copytree(EXAMPLE / "revisions", tmp_path / "revisions")
    workflow = revisions / first["headSha"] / "release.yml"
    source = workflow.read_text(encoding="utf-8")
    workflow.write_text(source.replace("max-parallel: 2", "max-parallel: '2'"), encoding="utf-8")
    output = tmp_path / "month.csv"

    assert main(_arguments(runs, revisions, output)) == 0

    assert "Compared 6 attempts across 3 commits and 2 workflow groups." in capsys.readouterr().out
    groups = {row["Commit SHA"]: row["Workflow group"] for row in _read_report(output)}
    assert groups[first["headSha"]] == groups[second["headSha"]]
    assert len(set(groups.values())) == 2


def test_monthly_requires_explicit_limits_for_dynamic_max_parallel(tmp_path, capsys):
    revisions = _revisions_with_two_slot_value(tmp_path, "${{ inputs.slots }}")
    output = tmp_path / "month.csv"
    args = _arguments(EXAMPLE / "runs.jsonl", revisions, output)

    assert main(args) == 2

    error = capsys.readouterr().err
    assert any(str(path) in error for path in revisions.glob("*/release.yml")
               if "inputs.slots" in path.read_text(encoding="utf-8"))
    assert "jobs.integration.strategy.max-parallel" in error
    assert "positive integer" in error and "--max-parallel" in error
    assert not output.exists()

    assert main([*args, "--max-parallel", "2", *SHARDS]) == 0
    stdout, stderr = capsys.readouterr()
    assert not stderr
    assert stdout.count("At most 2 in parallel") == 2


def test_monthly_groups_comments_and_yaml_format_changes(tmp_path, capsys):
    first, second, *_ = _read_runs(EXAMPLE / "runs.jsonl")
    original = EXAMPLE / "revisions" / first["headSha"] / "release.yml"
    for attempt in (first, second):
        attempt.pop("url")
        path = tmp_path / "revisions" / attempt["headSha"] / original.name
        path.parent.mkdir(parents=True)
        content = original.read_bytes()
        if attempt is second:
            content = content.replace(b"on: workflow_dispatch", b"'on': 'workflow_dispatch'  # Maintenance")
            content = content.replace(b"needs: [verify, arm64, smoke]", b"needs:\n      - verify\n      - arm64\n      - smoke")
            content = b"# Revision comment.\r\n" + content.replace(b"\n", b"\r\n")
        path.write_bytes(content)
    first["headSha"] = first["headSha"].upper()
    first["jobs"][0]["startedAt"] = "11/03/2026 14:30:00"
    runs = tmp_path / "runs.jsonl"
    output = tmp_path / "month.csv"
    cache = tmp_path / "cache.csv"
    cache.write_text(" Run ID , Run Attempt , JOB NAME , Cache Hit\n\n", encoding="utf-8-sig")
    _write_runs(runs, [first, second])
    assert main([*_arguments(runs, tmp_path / "revisions", output), "--cache", str(cache), "--cache-job", BUILD]) == 0
    stdout = capsys.readouterr().out
    assert "1 workflow group." in stdout
    assert "Unknown: 2 attempts." in stdout
    rows = _read_report(output)
    assert len({row["Workflow group"] for row in rows}) == 1
    assert {"Run URL", "Cache hit"}.isdisjoint(rows[0])
    assert {row["Commit SHA"] for row in rows} == {first["headSha"], second["headSha"]}
    assert {row[OBSERVED] for row in rows} == {"253", "259"}


@pytest.mark.parametrize(("first_value", "second_value"), [
    ("concurrency: release-2", "concurrency: release-4"),
    ("env: {FEATURE: off}", "env: {FEATURE: false}"),
])
def test_monthly_keeps_changed_settings_even_with_same_modeled_dependencies(tmp_path, capsys, first_value, second_value):
    attempts = _read_runs(EXAMPLE / "runs.jsonl")[:2]
    revisions = tmp_path / "revisions"
    original = (EXAMPLE / "revisions" / attempts[0]["headSha"] / "release.yml").read_text(encoding="utf-8")
    for attempt, value in zip(attempts, (first_value, second_value)):
        path = revisions / attempt["headSha"] / "release.yml"
        path.parent.mkdir(parents=True)
        path.write_text(f"{value}\n{original}", encoding="utf-8")
    runs, output = tmp_path / "runs.jsonl", tmp_path / "month.csv"
    _write_runs(runs, attempts)

    assert main(_arguments(runs, revisions, output)) == 0
    assert "2 workflow groups" in capsys.readouterr().out


@pytest.mark.parametrize(("changes", "error_column", "fix"), [
    ({"headSha": None}, "headSha", "Export headSha with gh."),
    ({"headSha": "a" * 40}, "headSha", "Save this commit's YAML there."),
    ({"status": "in_progress"}, "status", "re-export this attempt after it finishes."),
    ({"workflowDatabaseId": 9}, "workflowDatabaseId", "Collect runs for one workflow."),
])
def test_monthly_errors_name_the_export_line_column_and_fix(tmp_path, capsys, changes, error_column, fix):
    first, second, *_ = _read_runs(EXAMPLE / "runs.jsonl")
    runs = tmp_path / "runs.jsonl"
    output = tmp_path / "month.csv"
    _write_runs(runs, [first, {**second, **changes}])
    assert main(_arguments(runs, EXAMPLE / "revisions", output)) == 2
    stderr = capsys.readouterr().err
    assert f"{runs}: line 3, column {error_column!r}" in stderr and fix in stderr
    assert not output.exists()


def test_monthly_workflow_paths_must_stay_under_the_commit(tmp_path):
    for filename in (Path("../release.yml"), PureWindowsPath(r"\release.yml"), PureWindowsPath("C:release.yml")):
        with pytest.raises(ValueError, match="relative path inside each commit directory"):
            compare_monthly(tmp_path / "runs.jsonl", tmp_path, filename, GATE, (), None, None)


def _release(run_id, index, attempt, sha, status, jobs):
    start = datetime(2026, 11, 1, 10, tzinfo=timezone.utc) + timedelta(hours=21 * index, minutes=20 * (attempt - 1))
    timestamps = [(start + timedelta(seconds=when), start + timedelta(seconds=when + duration))
                  for when, duration in jobs]
    return {
        "databaseId": run_id, "attempt": attempt, "headSha": sha, "workflowDatabaseId": 820441,
        "url": f"https://example.invalid/fixture/container-release/actions/runs/{run_id}/attempts/{attempt}",
        "status": "completed", "conclusion": status, "createdAt": start.isoformat(),
        "jobs": [
            {
                "databaseId": 1000 * run_id + attempt * 100 + number, "name": name, "status": "completed",
                "conclusion": status if name == GATE else "success",
                "startedAt": begin.isoformat(), "completedAt": end.isoformat(),
            }
            for number, (name, (begin, end)) in enumerate(
                zip(["Prepare", BUILD, "Build container (arm64)", "Verify amd64", *SHARDS, "Package smoke", GATE],
                    timestamps), 1
            )
        ],
    }


def test_monthly_release_review_with_32_commits_and_four_reruns(tmp_path, capsys):
    listing, details, selected, output = (tmp_path / name for name in ("list.jsonl", "details.jsonl", "selected.jsonl", "month.csv"))
    revisions = tmp_path / "revisions"
    first = _read_runs(EXAMPLE / "runs.jsonl")[0]
    workflow = (EXAMPLE / "revisions" / first["headSha"] / "release.yml").read_bytes()
    listed, exported = [], []
    for index in range(32):
        commit = sha1(f"synthetic-container-release-{index}".encode()).hexdigest()
        path = revisions / commit / "release.yml"
        path.parent.mkdir(parents=True)
        path.write_bytes(workflow)
        amd = 170 if index < 21 else 340 + 3 * (index - 21)
        jobs = [(0, 25), (30, amd), (32, 110), (35 + amd, 20),
                (28, 110), (29, 100), (133, 90), (144, 80),
                (227, 20), (4 + max(55 + amd, 247), 12)]
        run_id = 816360100000 + index
        rerun = index % 8 == 0
        if rerun:
            exported.append(_release(run_id, index, 1, commit, "failure", jobs))
        success = _release(run_id, index, 2 if rerun else 1, commit, "success", jobs)
        exported.append(success)
        listed.append({key: value for key, value in success.items() if key != "jobs"})
        if rerun:
            listed[-1]["createdAt"] = exported[-2]["createdAt"]
    _write_runs(listing, listed)
    _write_runs(details, exported)
    assert len(exported) == 36 and sum(len(row["jobs"]) for row in exported) == 360

    assert main([
        "collect-runs", str(listing), str(details), "--repository", "fixture/container-release",
        "--workflow", "820441", "--from-date", "11/01/2026", "--through-date", "2026-11-30", "--output", str(selected),
    ]) == 0
    assert capsys.readouterr().out.splitlines()[0] == "Collected 32 attempts across 32 commits. Excluded 4 attempts."
    assert main([*_arguments(selected, revisions, output), "--format", "markdown"]) == 0
    stdout, _ = capsys.readouterr()
    assert "Compared 32 attempts across 32 commits and 1 workflow group." in stdout
    assert "Lowest modeled P90 for Promote production is 297.667 s with Cache (down 120.333 s)." in stdout
    rows = _read_report(output)
    assert len(rows) == 32 and len({row["Commit SHA"] for row in rows}) == 32
    assert sum(row["Run attempt"] == "2" for row in rows) == 4
    # Nearest rank is 29 of 32. The four shards take 190 s across two lanes.
    # The 29th attempt instead follows the amd64 → verify branch at 361 s + 20 s.
    # Add the 25 s preparation and 12 s gate, plus 14 s observed waits.
    assert _p90(rows, BASELINE) == _p90(rows, OPT_SHARDS) == 361 + 20 + 25 + 12
    assert _p90(rows, OBSERVED) == 361 + 20 + 25 + 12 + 14
    assert _p90(rows, OPT_CACHE) == pytest.approx(361 / 1.5 + 20 + 25 + 12, abs=1e-6)
    assert sum(float(row[SAVING]) == 0 for row in rows) == 21
