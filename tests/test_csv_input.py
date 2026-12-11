"""Exercise timing CSVs through the command line."""

import json

import pytest

from gatecurve.cli import main


HEADER = "id,duration_s,needs,target\n"


def test_verify_checks_a_certificate_against_the_original_gate_csv(tmp_path, capsys):
    path = tmp_path / "signoff.csv"
    path.write_text(
        "id;duration_s;needs;target;queue_s\n"
        "build;1.040,5;;true;7,5\n"
        "signoff;12,5;build;false;\n"
        "archive;1.800,0;signoff;false;\n",
        encoding="utf-8",
    )
    output = tmp_path / "analysis"
    options = ["--decimal-comma-csv", "--finish-at", "signoff"]
    assert main(["analyze", str(path), "--details", "--output-dir", str(output), *options]) == 0
    capsys.readouterr()
    pointer = json.loads((output / "current.json").read_text(encoding="utf-8"))
    certificate = output / pointer["generation"] / "certificate.json"

    assert main(["verify", str(path), str(certificate), *options]) == 0
    assert "Verified 1 speedup range for the declared workflow." in capsys.readouterr().out


def test_verify_csv_checks_exact_queue_and_runtime_against_a_json_certificate(tmp_path, capsys):
    reference = tmp_path / "reference.json"
    reference.write_text('{"jobs":[{"id":"export","duration_ms":2501875,"target":true}]}', encoding="utf-8")
    output = tmp_path / "analysis"
    assert main(["analyze", str(reference), "--details", "--output-dir", str(output)]) == 0
    capsys.readouterr()
    pointer = json.loads((output / "current.json").read_text(encoding="utf-8"))
    certificate = output / pointer["generation"] / "certificate.json"

    path = tmp_path / "gate.CSV"
    worksheet = (
        "id;duration_s;needs;target;queue_s;Wait Time (s);Notes\r\n"
        'export;2.501,875;;true;;1,234.5;"V\u00e9rifi\u00e9; pr\u00eat"'
    )
    path.write_bytes(worksheet.encode("utf-8-sig"))
    command = ["verify", str(path), str(certificate), "--decimal-comma-csv", "--finish-at", "export"]
    assert main(command) == 0
    assert "Verified 1 speedup range" in capsys.readouterr().out

    path.write_bytes(worksheet.replace("2.501,875", "2.501,876").encode("utf-8-sig"))
    assert main(command) == 2
    captured = capsys.readouterr()
    assert "certificate workflow digest does not match the input" in captured.err
    assert not captured.out


@pytest.mark.parametrize(("worksheet", "options", "message"), [
    ("id;duration_s;needs;target\nexport;2,501.875;;true", ["--decimal-comma-csv"],
     "line 2, column 'duration_s': invalid duration"),
    ("id,duration_s,needs,target,Wait Time (s),wait_s\nexport,2501.875,,true,0.25,9.75", [],
     "line 1, column 'wait_s': ambiguous queue headers"),
    ("id,duration_s,needs,target", [], "expected at least one job after the header"),
], ids=["mixed-locale-number", "conflicting-aliases", "header-only"])
def test_verify_csv_rejects_invalid_original_input(worksheet, options, message, tmp_path, capsys):
    path = tmp_path / "gate.csv"
    path.write_text(worksheet, encoding="utf-8")

    assert main(["verify", str(path), str(tmp_path / "certificate.json"), *options]) == 2
    captured = capsys.readouterr()
    assert message in captured.err
    assert not captured.out


def test_analyze_reads_a_decimal_comma_csv_without_resaving(tmp_path, capsys):
    path = tmp_path / "timings.csv"
    path.write_text(
        'id;duration_s;needs;target;Wait Time (s)\n'
        'compile;1.250,5;;true;0,25\n'
        'audit;800,125;;false;\n'
        'sign;15,25;"compile;audit";false;\n',
        encoding="utf-8",
    )

    assert main([
        "analyze", str(path), "--decimal-comma-csv", "--finish-at", "sign", "--speedup", "2",
        "--output-dir", str(tmp_path / "report"),
    ]) == 0
    captured = capsys.readouterr()
    assert "Modeled time to sign: 1,266 s." in captured.out
    assert "At 2x speedup: 815.375 s to sign, saving 450.625 s." in captured.out
    assert "Queue time column: 'Wait Time (s)'." in captured.err


def test_decimal_comma_csv_reads_bom_crlf_and_uses_the_exact_queue_column(tmp_path, capsys):
    path = tmp_path / "timings.CSV"
    path.write_bytes((
        "id;duration_s;needs;target;Wait Time (s);queue_s;Notes\r\n"
        'build;0,004;;true;1,234.50;;"Recheck \u2013 warm; cache"\r\n'
        "scan;1.234,500;;false;ignored;0,125;verified\r\n"
        'ship;2,005;"build;scan";false;ignored;;\r\n'
    ).encode("utf-8-sig"))
    output = tmp_path / "analysis"

    assert main(["analyze", str(path), "--decimal-comma-csv", "--details", "--output-dir", str(output)]) == 0

    captured = capsys.readouterr()
    assert "Modeled pipeline time: 1,236.63 s" in captured.out
    assert "Queue time column: 'queue_s'." in captured.err
    pointer = json.loads((output / "current.json").read_text(encoding="utf-8"))
    workflow = json.loads((output / pointer["generation"] / "workflow.json").read_text(encoding="utf-8"))
    assert workflow == {"jobs": [
        {"id": "build", "duration_ms": 4, "needs": [], "target": True},
        {"id": "scan", "duration_ms": 1234500, "needs": [], "target": False, "queue_ms": 125},
        {"id": "ship", "duration_ms": 2005, "needs": ["build", "scan"], "target": False},
    ]}


def test_decimal_comma_csv_accepts_one_record_at_the_duration_limit(tmp_path, capsys):
    path = tmp_path / "timings.csv"
    path.write_text("id;duration_s;needs;target\ncompile;1.000.000.000,0000;;true", encoding="utf-8")

    assert main(["analyze", str(path), "--decimal-comma-csv", "--output-dir", str(tmp_path / "report")]) == 0

    assert "Modeled pipeline time: 1,000,000,000 s" in capsys.readouterr().out


def test_decimal_comma_csv_option_requires_csv_input(tmp_path, capsys):
    path = tmp_path / "workflow.json"
    path.write_text('{"jobs": [{"id": "compile", "duration_ms": 4000}]}', encoding="utf-8")
    output = tmp_path / "report"

    assert main(["analyze", str(path), "--decimal-comma-csv", "--output-dir", str(output)]) == 2
    assert "--decimal-comma-csv requires a .csv timing file" in capsys.readouterr().err
    assert not output.exists()


@pytest.mark.parametrize(("record", "column", "guidance"), [
    ("compile;1,250.5;;true", "'duration_s'", "Use a decimal comma"),
    ("compile;0,0007;;true", "'duration_s'", "Round to whole milliseconds, for example 0,001 seconds"),
    ("compile;;;true", "'duration_s'", "missing duration. Enter nonnegative seconds, for example 1,250"),
    ("compile;1.000.000.000,001;;true", "'duration_s'", "seconds must be between 0 and 1.000.000.000"),
    ('compile;"1,25",;true', "unknown", "put semicolons immediately after closing quotes"),
    ("compile;1,25;;true;extra", "5", "Quote values containing semicolons"),
], ids=["mixed-locale", "submillisecond", "empty", "overflow", "wrong-separator", "excess-field"])
def test_decimal_comma_csv_rejects_bad_rows_before_replacing_a_report(record, column, guidance, tmp_path, capsys):
    path = tmp_path / "timings.csv"
    path.write_text(f"id;duration_s;needs;target\n{record}\n", encoding="utf-8")
    output = tmp_path / "analysis"
    output.mkdir()
    report = output / "report.html"
    report.write_text("previous report", encoding="utf-8")

    assert main(["analyze", str(path), "--decimal-comma-csv", "--output-dir", str(output)]) == 2

    captured = capsys.readouterr()
    assert f"line 2, column {column}" in captured.err
    assert guidance in captured.err
    assert captured.out == ""
    assert report.read_text(encoding="utf-8") == "previous report"


def test_analyze_reads_a_spreadsheet_export(tmp_path, capsys):
    path = tmp_path / "timings.CSV"
    path.write_bytes((
        "\r\n"
        " Notes , TARGET, Duration_S , ID , NeEdS \r\n"
        "\r\n"
        '"release\r\ncheck",false,0.004,publish, build ; scan \r\n'
        "   \r\n"
        'x,TRUE,"1,024.125",build,\r\n'
        ",false,8,scan,\r\n"
        'archive,false,"1,024,125",archive,\r\n'
    ).encode("utf-8-sig"))
    output = tmp_path / "analysis"

    assert main(["analyze", str(path), "--output-dir", str(output), "--details"]) == 0, capsys.readouterr().err

    pointer = json.loads((output / "current.json").read_text(encoding="utf-8"))
    workflow = json.loads((output / pointer["generation"] / "workflow.json").read_text(encoding="utf-8"))
    assert workflow == {"jobs": [
        {"id": "archive", "duration_ms": 1024125000, "needs": [], "target": False},
        {"id": "build", "duration_ms": 1024125, "needs": [], "target": True},
        {"id": "publish", "duration_ms": 4, "needs": ["build", "scan"], "target": False},
        {"id": "scan", "duration_ms": 8000, "needs": [], "target": False},
    ]}


@pytest.mark.parametrize(("queue_columns", "selected"), [
    ("queue_s,Wait Time (s)", "queue_s"), ("Wait Time (s),notes", "Wait Time (s)"),
])
def test_analyze_counts_queue_time_without_speeding_it_up(queue_columns, selected, tmp_path, capsys):
    path = tmp_path / "timings.csv"
    path.write_text(
        f"id,duration_s,needs,target,{queue_columns}\n"
        "build,10,,FALSE,1.250,ignored\n"
        "test,8,build,TRUE,3.500,ignored\n"
        "lint,1,,FALSE,,ignored\n",
        encoding="utf-8",
    )
    output = tmp_path / "analysis"

    assert main(["analyze", str(path), "--speedup", "2", "--details", "--output-dir", str(output)]) == 0
    captured = capsys.readouterr()
    assert f"Queue time column: {selected!r}." in captured.err
    assert "Modeled pipeline time: 22.75 s" in captured.out
    assert "At 2x speedup: 18.75 s, saving 4 s" in captured.out
    assert '<span>test<small>Targeted</small></span><strong>7.5 s</strong>' in (output / "report.html").read_text(
        encoding="utf-8"
    )
    assert main(["verify", "--output-dir", str(output), "--check-report"]) == 0


def test_analyze_locates_conflicting_queue_aliases(tmp_path, capsys):
    path = tmp_path / "timings.csv"
    path.write_text(
        '\nID,duration_s,needs,target," Wait Time (s) ",Wait_Seconds\n'
        "test,2,,true,1,9\n",
        encoding="utf-8",
    )

    output = tmp_path / "analysis"
    assert main(["analyze", str(path), "--output-dir", str(output)]) == 2

    error = capsys.readouterr().err
    assert "line 2, column 'Wait_Seconds'" in error
    assert "column 5 ('Wait Time (s)')" in error
    assert "Keep one queue header or name the intended column 'queue_s'" in error
    assert not output.exists()


def test_analyze_locates_a_duplicate_queue_header(tmp_path, capsys):
    path = tmp_path / "timings.csv"
    path.write_text(
        'id,duration_s,needs,target,Wait_s," WAIT_S "\ntest,2,,true,1,9\n',
        encoding="utf-8",
    )

    assert main(["analyze", str(path), "--output-dir", str(tmp_path / "analysis")]) == 2

    error = capsys.readouterr().err
    assert "line 1, column 'WAIT_S'" in error
    assert "duplicate header at column 6" in error
    assert "Rename or remove the duplicate header" in error


@pytest.mark.parametrize(("value", "guidance"), [
    ('"0,25"', "invalid queue time '0,25'. Use a decimal point for decimals"),
    ("0.0007", "Round to whole milliseconds, for example 0.001 seconds"),
    ("1e-3", "Enter a value such as 0.001"),
], ids=["decimal-comma", "submillisecond", "exponent"])
def test_analyze_locates_invalid_queue_time(value, guidance, tmp_path, capsys):
    path = tmp_path / "timings.csv"
    path.write_text(
        f'id,duration_s,needs,target," Wait Time (s) "\n\ntest,2,,true,{value}\n',
        encoding="utf-8",
    )

    assert main(["analyze", str(path), "--output-dir", str(tmp_path / "analysis")]) == 2

    error = capsys.readouterr().err
    assert "line 3, column 'Wait Time (s)'" in error
    assert guidance in error


def test_analyze_explains_how_to_leave_a_queue_value_blank(tmp_path, capsys):
    path = tmp_path / "timings.csv"
    path.write_text("id,duration_s,needs,target,Wait Time (s)\ntest,2,,true\n", encoding="utf-8")

    assert main(["analyze", str(path), "--output-dir", str(tmp_path / "analysis")]) == 2

    error = capsys.readouterr().err
    assert "line 2, column 'Wait Time (s)'" in error
    assert "Include an empty field for zero wait" in error


def test_analyze_skips_empty_spreadsheet_rows_with_queue_times(tmp_path, capsys):
    path = tmp_path / "timings.csv"
    path.write_bytes((
        'id,duration_s,needs,target," QuEuE_s ",Wait Time (s),Notes\r\n'
        'build,0.001,,false,"1,234.500",9999,preparation\r\n'
        ',,,\r\n'
        'test,2,build,true,,9999,verification\r\n'
    ).encode("utf-8-sig"))

    assert main(["analyze", str(path), "--speedup", "2", "--output-dir", str(tmp_path / "analysis")]) == 0

    captured = capsys.readouterr()
    assert "Queue time column: 'QuEuE_s'." in captured.err
    assert "Modeled pipeline time: 1,236.501 s" in captured.out
    assert "At 2x speedup: 1,235.501 s, saving 1 s" in captured.out


@pytest.mark.parametrize(("source", "line", "column"), [
    ("\nID,needs,target\nbuild,,true\n", 2, "'duration_s'"),
    ("ID,duration_s,Needs,target,id\nbuild,1,,true,duplicate\n", 1, "'id'"),
    (HEADER + "\nbuild,15,\n", 3, "'target'"),
    (HEADER + "build,1,024,,true\n", 2, "5"),
    (HEADER + 'build,"10,24",,true\n', 2, "'duration_s'"),
    (HEADER + "build,1.0001,,true\n", 2, "'duration_s'"),
    (HEADER + "build,1,,maybe\n", 2, "'target'"),
    (HEADER + "build linux,1,,true\n", 2, "'id'"),
    (HEADER + "build,1,missing,true\n", 2, "'needs'"),
    ('id,duration_s,needs,target,notes\nprep,1,,false,"first\nsecond"\n\nbuild,no,,true,\n', 5, "'duration_s'"),
])
def test_analyze_reports_the_csv_line_and_column(source, line, column, tmp_path, capsys):
    path = tmp_path / "timings.csv"
    path.write_text(source, encoding="utf-8")
    output = tmp_path / "analysis"

    assert main(["analyze", str(path), "--output-dir", str(output)]) == 2

    captured = capsys.readouterr()
    assert f"line {line}" in captured.err
    assert f"column {column}" in captured.err
    assert captured.out == ""
    assert not output.exists()


@pytest.mark.parametrize("record", ['"build,1,,true\n', 'build,"1,204.50" ,,true\n'])
def test_analyze_rejects_a_broken_csv_record(record, tmp_path, capsys):
    path = tmp_path / "timings.csv"
    path.write_text(HEADER + "\n" + record, encoding="utf-8")

    assert main(["analyze", str(path), "--output-dir", str(tmp_path / "analysis")]) == 2

    error = capsys.readouterr().err
    assert "line 3" in error
    assert "put commas immediately after closing quotes" in error


def test_analyze_reports_missing_duration_in_a_dirty_export(tmp_path, capsys):
    path = tmp_path / "timings.csv"
    path.write_bytes((
        " Notes , TARGET, Duration_S , ID , NeEdS \r\n"
        'joined,TRUE,"1,204.500",build,\r\n'
        "\r\n"
        '"smoke test\r\nretry",false,,smoke, build \r\n'
    ).encode("utf-8-sig"))

    assert main(["analyze", str(path), "--output-dir", str(tmp_path / "analysis")]) == 2

    error = capsys.readouterr().err
    assert "line 4, column 'duration_s'" in error
    assert "missing duration. Enter nonnegative seconds" in error


def test_analyze_locates_non_utf8_in_the_csv_export(tmp_path, capsys):
    path = tmp_path / "timings.csv"
    path.write_bytes(
        b"id,duration_s,needs,target,notes\r\n"
        b"build,1,,true,clean\r\n"
        b"test,2,build,false,Windows \x96 retry\r\n"
    )

    assert main(["analyze", str(path), "--output-dir", str(tmp_path / "analysis")]) == 2

    error = capsys.readouterr().err
    assert "line 3, column 'notes'" in error
    assert "Save the file as UTF-8 CSV" in error


def test_analyze_identifies_the_job_with_an_unknown_csv_dependency(tmp_path, capsys):
    path = tmp_path / "timings.csv"
    path.write_text(HEADER + "build,1,,false\nrelease,10,build;zz,true\n", encoding="utf-8")

    assert main(["analyze", str(path), "--output-dir", str(tmp_path / "analysis")]) == 2

    error = capsys.readouterr().err
    assert f"{path.name}: line 3, column 'needs'" in error
    assert "job 'release' lists unknown job ID 'zz'" in error
    assert "Replace it with an existing ID" in error
    assert "add a job row with ID 'zz'" in error
    assert "remove it from 'needs'" in error


@pytest.mark.parametrize("dependency", ["build", "test"])
def test_analyze_locates_a_csv_dependency_cycle(dependency, tmp_path, capsys):
    path = tmp_path / "timings.csv"
    path.write_text(
        HEADER + "deploy,1,build,false\n"
        f"build,1,{dependency},true\n"
        "test,1,build,false\n",
        encoding="utf-8",
    )

    assert main(["analyze", str(path), "--output-dir", str(tmp_path / "analysis")]) == 2

    error = capsys.readouterr().err
    assert "line 3, column 'needs'" in error
    assert f"'build' depends on {dependency!r}" in error
    assert "Remove or correct a dependency in the cycle" in error
