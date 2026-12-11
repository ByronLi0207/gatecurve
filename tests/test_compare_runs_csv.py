"""Check spreadsheet headers through the run comparison command."""

import csv

import pytest

from gatecurve.cli import main


@pytest.fixture
def comparison(tmp_path):
    source = tmp_path / "jobs.csv"
    graph = tmp_path / "needs.json"
    output = tmp_path / "comparison.csv"
    graph.write_text('{"Promote gate": []}', encoding="utf-8")
    header = ["Run ID", "Run Attempt", "Job Name", "Started At UTC", "Completed At UTC", "Wall Seconds"]
    row = ["000123", "1", "Promote gate", "2026-12-01T10:00:00Z", "2026-12-01T10:00:30Z", "30"]

    def run():
        with source.open("w", encoding="utf-8-sig", newline="") as stream:
            csv.writer(stream).writerows([header, row])
        return main([
            "compare-runs", str(source), "--needs", str(graph), "--finish-at", "Promote gate",
            "--scenario", "Cache", "1.5", "Promote gate",
            "--scenario", "Check", "1.25", "Promote gate", "--output", str(output),
        ])

    return header, row, output, run


def test_compare_runs_accepts_spreadsheet_wall_time_header(comparison):
    header, _, output, run = comparison
    header[-1] = "Wall Time (s)"
    assert run() == 0
    with output.open(encoding="utf-8-sig", newline="") as stream:
        assert next(csv.DictReader(stream))["Modeled baseline (s)"] == "30"


@pytest.mark.parametrize("trailing_cells", [[], ["", " "]])
def test_compare_runs_ignores_empty_trailing_spreadsheet_columns(comparison, trailing_cells):
    header, row, output, run = comparison
    header.extend(["Runner Label", "", " "])
    row.extend(["pool", *trailing_cells])
    assert run() == 0
    assert output.is_file()


def test_compare_runs_rejects_data_in_unnamed_trailing_column(comparison, capsys):
    header, row, output, run = comparison
    header.extend(["", ""])
    row.extend(["", "0"])
    assert run() == 2
    error = capsys.readouterr().err
    assert "line 2, column 8: this column has data but no header. Give it a name or clear its cells." in error
    assert not output.exists()


@pytest.mark.parametrize(("header_update", "message"), [
    (["", "Wall Seconds"], "line 1, column 6: add a header name or delete this column"),
    (["Wall Seconds", "Wall Time (s)"], "line 1, column 7: duplicate header. Keep one 'wall_seconds' column"),
])
def test_compare_runs_rejects_interior_blank_and_duplicate_headers(comparison, capsys, header_update, message):
    header, _, output, run = comparison
    header[-1:] = header_update
    assert run() == 2
    assert message in capsys.readouterr().err
    assert not output.exists()


def test_compare_runs_lists_expected_headers_for_mismatched_export(comparison, capsys):
    header, _, output, run = comparison
    header[-1] = "Job Runtime"
    assert run() == 2
    error = capsys.readouterr().err
    assert "line 1, column 'wall_seconds': missing required header" in error
    assert (
        "Expected required headers are run_id, run_attempt, job_name, "
        "started_at_utc, completed_at_utc, wall_seconds."
    ) in error
    assert not output.exists()
