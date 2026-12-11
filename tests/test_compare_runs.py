"""Check weekly comparisons using separately calculated gate times."""

import csv
import json
from pathlib import Path

import pytest

from gatecurve.cli import main


EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


@pytest.fixture
def weekly(tmp_path):
    source = tmp_path / "ci-jobs.csv"
    graph = tmp_path / "release-needs.json"
    output = tmp_path / "weekly.csv"
    graph.write_text(json.dumps({
        "checkout": [], "image (amd64)": ["checkout"], "integration 01": ["checkout"],
        "integration 02": ["checkout"],
        "release-gate": ["image (amd64)", "integration 01", "integration 02"],
        "publish": ["release-gate"],
    }))
    source.write_text(
        " RUN_ID ,Run_Attempt, JOB_NAME ,Started_at_utc, Completed_at_utc , WALL SECONDS ,Cache_Hit\n"
        "000123,1,checkout,2026-12-01T10:00:00Z,2026-12-01T10:00:10Z,10,\n"
        "000123,1,image (amd64),12/01/2026 10:00:15,12/01/2026 10:01:45,90,false\n"
        "000123,1,integration 01,2026-12-01 10:00:15,2026-12-01 10:01:15,60,\n"
        "000123,1,integration 02,2026-12-01 10:00:15,2026-12-01 10:01:05,50,\n"
        "000123,1,release-gate,2026-12-01T11:02:05+01:00,2026-12-01T11:02:10+01:00,5,\n"
        '000123,1,publish,2026-12-01 10:02:10,2026-12-01 10:23:00,"1,250",\n'
        "\n"
        "000123,2,checkout,2026-12-01T10:00:00Z,2026-12-01T10:00:10Z,10,\n"
        "000123,2,image (amd64),12/01/2026 10:00:15,12/01/2026 10:00:55,40,true\n"
        "000123,2,integration 01,2026-12-01 10:00:15,2026-12-01 10:01:55,100,\n"
        "000123,2,integration 02,2026-12-01 10:00:15,2026-12-01 10:01:05,50,\n"
        "000123,2,release-gate,2026-12-01 10:02:20,2026-12-01 10:02:25,5,\n"
        '000123,2,publish,2026-12-01 10:02:25,2026-12-01 10:23:15,"1,250",\n'
        "000124,1,checkout,2026-12-01T10:00:00Z,2026-12-01T10:00:10Z,10,\n"
        "000124,1,image (amd64),12/01/2026 10:00:15,12/01/2026 10:02:15,120,false\n"
        "000124,1,integration 01,2026-12-01 10:00:15,2026-12-01 10:01:35,80,\n"
        "000124,1,integration 02,2026-12-01 10:00:15,2026-12-01 10:01:45,90,\n"
        "000124,1,release-gate,2026-12-01 10:02:45,2026-12-01 10:02:50,5,\n"
        '000124,1,publish,2026-12-01 10:02:50,2026-12-01 10:23:40,"1,250",\n',
        encoding="utf-8-sig",
    )
    args = ["compare-runs", str(source), "--needs", str(graph), "--finish-at", "release-gate", "--output", str(output)]
    scenarios = [
        "--scenario", "Cache", "1.5", "image (amd64)",
        "--scenario", "Shards", "5/4", "integration 01", "integration 02",
    ]
    return source, graph, output, args, scenarios


def test_compare_runs_keeps_attempt_keys_and_reports_independent_gate_times(weekly, capsys):
    _, _, output, args, scenarios = weekly
    assert main(args + scenarios + ["--cache-job", "image (amd64)", "--format", "markdown"]) == 0
    stdout, stderr = capsys.readouterr()
    assert stdout.startswith("Lower modeled P90 for release-gate: Cache at 115 s (down 20 s from 135 s).")
    assert "| Gate time | P50 | P90 | Median saving per attempt | P90 drop | Attempts with no saving |" in stdout
    assert "All times and savings are in seconds." in stdout
    assert "| Observed gate time | 145 | 170 |" in stdout
    assert "| Modeled baseline | 115 | 135 |" in stdout
    assert "| Cache | 105 | 115 | 30 | 20 | 1 |" in stdout
    assert "| Shards | 105 | 135 | 0 | 0 | 2 |" in stdout
    assert "| No | 2 | 30 | 0 |" in stdout
    assert "- Cache at 1.5x: image (amd64)." in stdout
    assert "- Shards at 5/4x: integration 01, integration 02." in stdout
    assert "queue" in stdout and "nearest rank" in stdout
    assert stderr.endswith(f"Saved run comparison: {output}\n")
    assert output.read_bytes().startswith(b"\xef\xbb\xbf")
    with output.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        rows = list(reader)
    assert reader.fieldnames == [
        "Run ID", "Run attempt", "Gate job", "First job start (UTC)", "Gate finish (UTC)",
        "Cache hit", "Observed gate time (s)", "Modeled baseline (s)",
        "Scenario Cache gate time (s)", "Scenario Cache saving (s)",
        "Scenario Shards gate time (s)", "Scenario Shards saving (s)",
    ]
    assert [(row["Run ID"], row["Run attempt"]) for row in rows] == [("000123", "1"), ("000123", "2"), ("000124", "1")]
    # Each gate has 10 + 5 seconds of serial work. Between them take the
    # maximum of the parallel branches, dividing only the selected jobs.
    expected = [(130, 105, 75, 30, 105, 0), (145, 115, 115, 0, 95, 20), (170, 135, 105, 30, 135, 0)]
    columns = (
        "Observed gate time (s)", "Modeled baseline (s)",
        "Scenario Cache gate time (s)", "Scenario Cache saving (s)",
        "Scenario Shards gate time (s)", "Scenario Shards saving (s)",
    )
    for row, times in zip(rows, expected):
        assert tuple(float(row[column]) for column in columns) == pytest.approx(times)
        assert row["Gate job"] == "release-gate"
    assert [row["Cache hit"] for row in rows] == ["No", "Yes", "No"]
    assert rows[0]["First job start (UTC)"] == "2026-12-01T10:00:00Z"
    assert rows[0]["Gate finish (UTC)"] == "2026-12-01T10:02:10Z"


def test_compare_runs_keeps_unambiguous_links_by_attempt(weekly):
    source, _, output, args, scenarios = weekly
    first = "https://example.org/runs/000123/attempts/1"
    second = "https://example.org/runs/000123/attempts/2"
    links = {
        ("000123", "1", "checkout"): first,
        ("000123", "2", "publish"): second,
        ("000124", "1", "checkout"): "https://example.org/runs/000124",
        ("000124", "1", "publish"): "https://example.org/runs/000124/attempts/1",
    }
    with source.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream)
        header, *records = reader
    with source.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow([*header, "run_url"])
        for record in records:
            writer.writerow([*record, links.get(tuple(record[:3]), "")] if record else [])

    assert main(args + scenarios) == 0
    with output.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert [(row["Run ID"], row["Run attempt"], row["Run URL"]) for row in rows] == [
        ("000123", "1", first), ("000123", "2", second), ("000124", "1", ""),
    ]


@pytest.mark.parametrize(("before", "after", "location", "fix"), [
    ("1,250", "12,50", "line 7, column 'wall_seconds'", "decimal point"),
    ("12/01/2026 10:00:15", "12/32/2026 10:00:15", "line 3, column 'started_at_utc'", "ISO timestamp"),
    ("12/01/2026 10:00:15", "30/11/2026 10:00:15", "line 3, column 'started_at_utc'", "Convert day-first spreadsheet dates"),
    ("2026-12-01T11:02:10+01:00", "2026-12-01T11:02:00+01:00", "line 6, column 'completed_at_utc'", "at or after"),
    (",publish,2026-12-01 10:02:10", ",checkout,2026-12-01 10:02:10", "line 7, column 'job_name'", "one row"),
    (",publish,2026-12-01 10:02:10", ",upload,2026-12-01 10:02:10", "line 7, column 'job_name'", "dependency map"),
    (",90,false", ",90,maybe", "line 3, column 'cache_hit'", "true or false"),
])
def test_bad_export_has_row_and_repair(weekly, capsys, before, after, location, fix):
    source, _, output, args, scenarios = weekly
    source.write_text(source.read_text(encoding="utf-8-sig").replace(before, after, 1))
    assert main(args + scenarios + ["--cache-job", "image (amd64)"]) == 2
    error = capsys.readouterr().err
    assert f"{source}: {location}" in error
    assert fix in error
    assert not output.exists()


@pytest.mark.parametrize("markdown", [False, True])
def test_compare_runs_warns_when_slash_dates_could_be_day_first(weekly, capsys, markdown):
    source, _, output, args, scenarios = weekly
    flags = ["--format", "markdown"] if markdown else []
    assert main(args + scenarios + flags) == 0
    stdout, stderr = capsys.readouterr()
    warning = "Ambiguous slash dates were read month first (MM/DD/YYYY)."
    assert f"gatecurve: warning: {source}: line 3, column 'started_at_utc': {warning}" in stderr
    assert stderr.count(warning) == 1
    assert "convert both timestamp columns to ISO" in stderr
    if markdown:
        assert f"> {warning}" in stdout
    assert output.exists()


def test_missing_job_keeps_a_previous_csv(weekly, capsys):
    source, _, output, args, scenarios = weekly
    lines = source.read_text(encoding="utf-8-sig").splitlines()
    source.write_text("\n".join(lines[:6] + lines[7:]) + "\n")
    output.write_text("previous comparison")
    assert main(args + scenarios) == 2
    assert "attempt 1" in capsys.readouterr().err
    assert output.read_text() == "previous comparison"


def test_text_summary_and_output_collision(weekly, capsys):
    source, _, output, args, scenarios = weekly
    source.write_text(source.read_text(encoding="utf-8-sig").replace("12/01/2026", "2026-12-01"))
    assert main(args + scenarios) == 0
    stdout, stderr = capsys.readouterr()
    assert not stderr
    conclusion, saved, scope = stdout.splitlines()
    assert conclusion.startswith("Lower modeled P90")
    assert saved == f"Saved run comparison: {output}"
    assert scope.startswith("Compared 3 attempts")
    with output.open(encoding="utf-8-sig", newline="") as stream:
        columns = next(csv.reader(stream))
    assert "Cache hit" not in columns
    original = source.read_bytes()
    assert main(args[:-1] + [str(source)] + scenarios) == 2
    assert "would overwrite an input" in capsys.readouterr().err
    assert source.read_bytes() == original


def test_documented_export_and_nearest_rank_p90(tmp_path, capsys):
    output = tmp_path / "weekly.csv"
    assert main([
        "compare-runs", str(EXAMPLES / "weekly-ci-jobs.csv"),
        "--needs", str(EXAMPLES / "weekly-release-needs.json"), "--finish-at", "release-gate",
        "--scenario", "Cache", "1.5", "image-amd64",
        "--scenario", "Shards", "1.25", "integration-01", "integration-02", "integration-03", "integration-04",
        "--cache-job", "image-amd64", "--output", str(output), "--format", "markdown",
    ]) == 0
    stdout, _ = capsys.readouterr()
    # The 11th of 12 sorted gate times is P90, even though the slowest attempt was 1,465 s.
    assert "| Modeled baseline | 403 | 1,307 |" in stdout
    assert "| No | 4 | 263 | 38.5 |" in stdout
    with output.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        rows = list(reader)
    assert len(rows) == 12
    assert len(reader.fieldnames) == 13
    assert rows[0]["Workflow name"] == "Synthetic release example"
    assert float(rows[0]["Scenario Cache gate time (s)"]) == pytest.approx(3145 / 3)


def test_scenario_csv_headers_keep_formula_like_names_as_text(weekly):
    _, _, output, args, scenarios = weekly
    scenarios[1] = '=Cache, "quick"'
    assert main(args + scenarios) == 0
    with output.open(encoding="utf-8-sig", newline="") as stream:
        first = next(csv.DictReader(stream))
    assert first['Scenario =Cache, "quick" gate time (s)'] == "75"
    assert first['Scenario =Cache, "quick" saving (s)'] == "30"


def test_same_scenario_times_report_a_tie(weekly, capsys):
    _, _, _, args, _ = weekly
    assert main(args + ["--scenario", "A", "1", "checkout", "--scenario", "B", "1", "release-gate"]) == 0
    assert "Both scenarios have a modeled P90 of 135 s" in capsys.readouterr().out


def test_unknown_target_and_missing_second_scenario(weekly, capsys):
    _, graph, output, args, scenarios = weekly
    assert main(args + scenarios[:4]) == 2
    assert "exactly two" in capsys.readouterr().err
    assert main(args + scenarios[:-1] + ["integration-typo"]) == 2
    assert f"{graph}: scenario 'Shards' targets unknown job 'integration-typo'" in capsys.readouterr().err
    assert not output.exists()


def test_invalid_dependencies_name_the_graph_and_job(weekly, capsys):
    _, graph, output, args, scenarios = weekly
    payload = json.loads(graph.read_text())
    payload["checkout"] = ["publish"]
    graph.write_text(json.dumps(payload))
    assert main(args + scenarios) == 2
    assert f"{graph}: job " in capsys.readouterr().err
    assert not output.exists()


def test_missing_runtime_explains_how_to_repair_the_attempt(weekly, capsys):
    source, _, output, args, scenarios = weekly
    source.write_text(
        source.read_text(encoding="utf-8-sig").replace(",90,false", ",,false", 1),
        encoding="utf-8-sig",
    )

    assert main(args + scenarios) == 2
    error = capsys.readouterr().err
    assert f"{source}: line 3, column 'wall_seconds': missing duration." in error
    assert "Enter the recorded runtime in seconds" in error
    assert "completed_at_utc minus started_at_utc if those timestamps measure runtime" in error
    assert "remove the whole attempt if runtime is unavailable" in error
    assert not output.exists()
