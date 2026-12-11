"""Check the offline bridge from GitHub CLI exports to compare-runs."""

import csv
import json

import pytest

from gatecurve.cli import main


@pytest.fixture
def monthly(tmp_path):
    runs = tmp_path / "runs.jsonl"
    workflow = tmp_path / "release.yml"
    cache = tmp_path / "cache.csv"
    output = tmp_path / "prepared"
    workflow.write_text(
        """on: push
jobs:
  setup:
    name: Setup
    runs-on: ubuntu-latest
  image:
    name: Build image
    needs: setup
    runs-on: ubuntu-latest
  integration:
    name: Integration (${{ matrix.shard }}/2)
    needs: setup
    runs-on: ubuntu-latest
    strategy:
      matrix:
        shard: [1, 2]
  gate:
    name: Promote gate
    needs: [image, integration]
    runs-on: ubuntu-latest
""",
        encoding="utf-8",
    )
    rows = [
        ("Setup", "2026-11-09T09:00:00+01:00", "2026-11-09T08:00:12Z"),
        ("Build image", "11/09/2026 08:00:13", "2026-11-09T08:21:03.25Z"),
        ("Integration (1/2)", "2026-11-09 08:00:15", "2026-11-09 08:15:15"),
        ("Integration (2/2)", "2026-11-09T08:01:00Z", "2026-11-09T08:14:20Z"),
        ("Promote gate", "2026-11-09T08:21:08Z", "2026-11-09T08:21:14Z"),
    ]
    records = []
    url = "https://example.invalid/release/ci/actions/runs/52073280001"
    for attempt in (1, 2):
        records.append({
            "databaseId": 52073280001, "attempt": attempt, "conclusion": "success",
            "url": url if attempt == 1 else f"{url}/attempts/2", "workflowName": "Release",
            "jobs": [
                {"databaseId": attempt * 100 + index, "name": name, "startedAt": start,
                 "completedAt": end, "status": "completed", "conclusion": "success", "steps": []}
                for index, (name, start, end) in enumerate(rows)
            ],
        })
    records[1]["jobs"].reverse()
    runs.write_text("\n".join(["", json.dumps(records[0]), "", json.dumps(records[1])]), encoding="utf-8-sig")
    cache.write_text(
        "\n Run ID , Run_Attempt , JOB NAME ,Cache Hit,Note\n"
        "52073280001,1,Build image,False,first run\n\n"
        "52073280001,2,Build image,1,warm cache\n",
        encoding="utf-8-sig",
    )
    args = [
        "prepare-runs", str(runs), "--workflow", str(workflow), "--cache", str(cache),
        "--output-dir", str(output),
    ]
    return runs, workflow, cache, output, args, records


def test_prepare_runs_feeds_compare_runs_with_original_keys_and_times(monthly, tmp_path, capsys):
    _, _, _, output, args, _ = monthly
    assert main(args) == 0
    stdout, stderr = capsys.readouterr()
    lines = stdout.splitlines()
    assert lines[0].startswith("Prepared 10 job rows from 2 run attempts.")
    assert lines[1] == f"Saved jobs: {output / 'jobs.csv'}"
    assert lines[2] == f"Saved draft dependencies: {output / 'release-needs.json'}"
    assert not stderr

    jobs = output / "jobs.csv"
    assert jobs.read_bytes().startswith(b"\xef\xbb\xbf")
    with jobs.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        rows = list(reader)
    assert reader.fieldnames == [
        "run_id", "run_attempt", "job_name", "started_at_utc", "completed_at_utc", "wall_seconds",
        "job_id", "cache_hit", "run_url",
    ]
    image_rows = [row for row in rows if row["job_name"] == "Build image"]
    assert [(row["run_id"], row["run_attempt"], row["job_id"], row["cache_hit"]) for row in image_rows] == [
        ("52073280001", "1", "101", "false"),
        ("52073280001", "2", "201", "true"),
    ]
    assert rows[0]["started_at_utc"] == "2026-11-09T08:00:00Z"
    # 08:21:03.250 minus 08:00:13 is 20 minutes and 50.250 seconds.
    assert float(image_rows[0]["wall_seconds"]) == pytest.approx(21 * 60 - 9.75)
    needs_path = output / "release-needs.json"
    needs = json.loads(needs_path.read_text(encoding="utf-8"))
    assert needs == {
        "Setup": [], "Build image": ["Setup"], "Integration (1/2)": ["Setup"],
        "Integration (2/2)": ["Setup"], "Promote gate": ["Build image", "Integration (1/2)", "Integration (2/2)"],
    }

    result = tmp_path / "month.csv"
    assert main([
        "compare-runs", str(jobs), "--needs", str(needs_path), "--finish-at", "Promote gate",
        "--scenario", "Cache", "1.5", "Build image",
        "--scenario", "Shards", "1.25", "Integration (1/2)", "Integration (2/2)",
        "--cache-job", "Build image", "--output", str(result), "--format", "markdown",
    ]) == 0
    with result.open(encoding="utf-8-sig", newline="") as stream:
        first, second = csv.DictReader(stream)
    assert first["Run URL"].endswith("/52073280001/attempts/1")
    assert second["Run URL"].endswith("/52073280001/attempts/2")
    assert [first["Cache hit"], second["Cache hit"]] == ["No", "Yes"]
    assert float(first["Observed gate time (s)"]) == pytest.approx(21 * 60 + 14)
    assert float(first["Modeled baseline (s)"]) == pytest.approx(12 + 1250.25 + 6)
    assert float(first["Scenario Cache gate time (s)"]) == pytest.approx(12 + 900 + 6)
    assert float(first["Scenario Shards gate time (s)"]) == pytest.approx(12 + 1250.25 + 6)


def test_prepare_runs_keeps_actions_on_and_off_matrix_labels(monthly, tmp_path, capsys):
    runs, workflow, _, output, args, records = monthly
    yaml = workflow.read_text(encoding="utf-8")
    workflow.write_text(
        yaml.replace("Integration (${{ matrix.shard }}/2)", "Playback ${{ matrix.shard }}")
        .replace("shard: [1, 2]", "shard: [on, off]"),
        encoding="utf-8",
    )
    labels = {"Integration (1/2)": "Playback on", "Integration (2/2)": "Playback off"}
    for attempt in records:
        for job in attempt["jobs"]:
            job["name"] = labels.get(job["name"], job["name"])
    runs.write_text("\n".join(map(json.dumps, records)), encoding="utf-8")

    assert main(args) == 0
    needs_path = output / "release-needs.json"
    needs = json.loads(needs_path.read_text(encoding="utf-8"))
    assert needs["Playback on"] == needs["Playback off"] == ["Setup"]
    assert needs["Promote gate"] == ["Build image", "Playback on", "Playback off"]
    assert main([
        "compare-runs", str(output / "jobs.csv"),
        "--needs", str(needs_path), "--finish-at", "Promote gate",
        "--scenario", "Cache", "1.5", "Build image",
        "--scenario", "Captions", "2", "Playback on",
        "--output", str(tmp_path / "weekly.csv"),
    ]) == 0
    assert "Lower modeled P90 for Promote gate: Cache at 918 s" in capsys.readouterr().out


def test_prepare_runs_keeps_exact_actions_matrix_labels_with_bom_and_crlf(monthly):
    runs, workflow, _, output, _, records = monthly
    yaml = workflow.read_text(encoding="utf-8")
    values = "[on, !!bool false, 010, '010', Caf\u00e9, '1,25']"
    workflow.write_bytes(
        yaml.replace("shard: [1, 2]", f"shard: {values}").replace("\n", "\r\n").encode("utf-8-sig")
    )
    attempt = records[0]
    setup, image, first_shard, _, gate = attempt["jobs"]
    names = [f"Integration ({value}/2)" for value in ("on", "false", "10", "010", "Caf\u00e9", "1,25")]
    shards = [
        dict(first_shard, databaseId=200 + index, name=name)
        for index, name in enumerate(names)
    ]
    attempt["jobs"] = [setup, image, *shards, gate]
    runs.write_bytes((json.dumps(attempt, ensure_ascii=False) + "\r\n").encode("utf-8-sig"))

    assert main([
        "prepare-runs", str(runs), "--workflow", str(workflow), "--output-dir", str(output),
    ]) == 0
    needs = json.loads((output / "release-needs.json").read_text(encoding="utf-8"))
    assert needs["Promote gate"] == ["Build image", *names]
    assert all(needs[name] == ["Setup"] for name in names)
    with (output / "jobs.csv").open(encoding="utf-8-sig", newline="") as stream:
        assert [row["job_name"] for row in csv.DictReader(stream)] == ["Setup", "Build image", *names, "Promote gate"]


@pytest.mark.parametrize(("shards", "archived_label", "diagnostic"), [
    ("[on, null]", "false", "expected literal scalar matrix values"),
    ("[on, false, 'false']", "false", "ambiguous display name 'Integration (false/2)'"),
    ("[on, !!bool off]", "false", "Boolean (true or false)"),
    ("[on, !!bool auto]", "false", "Boolean (true or false)"),
    ("[on, !!int 1_0]", "10", "integer"),
    ("[on, !!int '1,25']", "10", "integer"),
    ("[on, !!float '']", "10", "floating-point number"),
])
def test_prepare_runs_rejects_invalid_actions_matrix_input(monthly, capsys, shards, archived_label, diagnostic):
    runs, workflow, _, output, _, records = monthly
    yaml = workflow.read_text(encoding="utf-8")
    valid_yaml = yaml.replace("shard: [1, 2]", f"shard: [on, '{archived_label}']")
    workflow.write_text(valid_yaml, encoding="utf-8")
    attempt = records[0]
    attempt["jobs"][2]["name"] = "Integration (on/2)"
    attempt["jobs"][3]["name"] = f"Integration ({archived_label}/2)"
    runs.write_text(json.dumps(attempt), encoding="utf-8")
    args = ["prepare-runs", str(runs), "--workflow", str(workflow), "--output-dir", str(output)]
    assert main(args) == 0
    before = {path: path.read_bytes() for path in output.iterdir()}
    capsys.readouterr()

    workflow.write_text(yaml.replace("shard: [1, 2]", f"shard: {shards}"), encoding="utf-8")
    assert main(args) == 2
    stderr = capsys.readouterr().err
    assert str(workflow) in stderr and diagnostic in stderr
    if "!!" in shards:
        assert "workflow YAML at line " in stderr and "column " in stderr
    assert {path: path.read_bytes() for path in output.iterdir()} == before


@pytest.mark.parametrize(("value", "known"), [
    ("1", True), ("'1'", True), ("${{ fromJSON('1') }}", True), ("${{ inputs.slots }}", False), ("true", False),
])
def test_prepare_runs_writes_only_constant_integer_limits(monthly, value, known, capsys):
    _, workflow, _, output, args, _ = monthly
    text = workflow.read_text(encoding="utf-8").replace("      matrix:", f"      max-parallel: {value}\n      matrix:")
    workflow.write_text(text, encoding="utf-8")
    assert main(args) == 0
    stderr = capsys.readouterr().err
    data = json.loads((output / "release-needs.json").read_text(encoding="utf-8"))
    if known:
        assert not stderr
        assert data["max_parallel"] == [{"limit": 1, "jobs": ["Integration (1/2)", "Integration (2/2)"]}]
        data = data["needs"]
    else:
        assert "max_parallel" not in data
        assert "warning:" in stderr and str(workflow) in stderr
        assert "jobs.integration.strategy.max-parallel" in stderr and value.casefold() in stderr.casefold()
        assert "compare-runs" in stderr and "--max-parallel N JOB [JOB ...] per group" in stderr
    assert data["Promote gate"] == ["Build image", "Integration (1/2)", "Integration (2/2)"]


@pytest.mark.parametrize("cache_option", [False, True])
def test_prepare_runs_omits_optional_columns_without_values(monthly, cache_option):
    runs, _, cache, output, args, records = monthly
    for row in records:
        del row["url"]
    runs.write_text("\n".join(map(json.dumps, records)), encoding="utf-8")
    cache.write_text("run_id,run_attempt,job_name,cache_hit\n52073280001,1,Build image,\n", encoding="utf-8")
    assert main(args if cache_option else args[:4] + args[6:]) == 0
    with (output / "jobs.csv").open(encoding="utf-8-sig", newline="") as stream:
        header = next(csv.reader(stream))
    assert "cache_hit" not in header and "run_url" not in header


@pytest.mark.parametrize(("case", "column", "repair"), [
    ("malformed", "column", "one JSON object per line"),
    ("duplicate", "'attempt'", "only once"),
    ("incomplete", "'jobs'", "every job"),
    ("timestamp", "'jobs[5].completedAt'", "ISO timestamp"),
    ("backwards", "'jobs[5].completedAt'", "at or after"),
    ("submillisecond", "'jobs[5].completedAt'", "whole milliseconds"),
    ("failure", "'jobs[5].conclusion'", "successful"),
    ("wrong_link", "'url'", "exact attempt"),
])
def test_bad_run_export_reports_location_and_writes_no_pair(monthly, capsys, case, column, repair):
    runs, _, _, output, args, records = monthly
    first, second = records
    setup = second["jobs"][-1]
    if case == "duplicate":
        second["attempt"] = 1
    elif case == "incomplete":
        second["jobs"].pop()
    elif case == "timestamp":
        setup["completedAt"] = "2026-13-09T08:00Z"
    elif case == "backwards":
        setup["completedAt"] = "2026-11-09T07:59:59Z"
    elif case == "submillisecond":
        setup["completedAt"] = "2026-11-09T08:00:12.0001Z"
    elif case == "failure":
        setup["conclusion"] = "failure"
    elif case == "wrong_link":
        second["url"] = second["url"].replace("/attempts/2", "/attempts/1")
    runs.write_text(f"{json.dumps(first)}\n\n" + ("{" if case == "malformed" else json.dumps(second)), encoding="utf-8")
    assert main(args) == 2
    error = capsys.readouterr().err
    assert f"{runs}: line 3" in error and column in error and repair in error
    assert not output.exists()


@pytest.mark.parametrize(("row", "column", "repair"), [
    ("52073280001,2,Build image,maybe", "'cache_hit'", "true or false"),
    ("52073280001,2,Unknown,true", "'job_name'", "match"),
    ("52073280001,1,Build image,true", "'job_name'", "once"),
    ("52073280001,2,Build image", "'cache_hit'", "missing field"),
])
def test_bad_cache_export_reports_location_without_replacing_outputs(monthly, capsys, row, column, repair):
    _, _, cache, output, args, _ = monthly
    assert main(args) == 0
    before = {path: path.read_bytes() for path in output.glob("*") if path.suffix in (".csv", ".json")}
    cache.write_text("run_id,run_attempt,job_name,cache_hit\n52073280001,1,Build image,false\n\n" + row,
                     encoding="utf-8-sig")
    assert main(args) == 2
    error = capsys.readouterr().err
    assert f"{cache}: line 4" in error and column in error and repair in error
    assert {path: path.read_bytes() for path in before} == before


@pytest.mark.parametrize(("change", "message"), [
    ("missing", "unmatched archived display names"),
    ("cycle", "contain a cycle"),
    ("syntax", "line"),
])
def test_prepare_runs_rejects_unresolved_workflow_dependencies(monthly, capsys, change, message):
    _, workflow, _, output, args, _ = monthly
    text = workflow.read_text(encoding="utf-8")
    if change == "missing":
        text = text.replace("name: Setup", "name: Set up")
    elif change == "cycle":
        text = text.replace("name: Setup", "name: Setup\n    needs: gate")
    else:
        text += "  invalid: [\n"
    workflow.write_text(text, encoding="utf-8")
    assert main(args) == 2
    error = capsys.readouterr().err
    assert str(workflow) in error and message in error
    assert not output.exists()
