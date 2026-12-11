"""Exercise input edge cases through the GitLab import command."""

import json
import subprocess
import sys

import pytest

from gatecurve.cli import main


START = "2026-12-10T09:00:00Z"
FINISH = "2026-12-10T09:00:12Z"


def _import(tmp_path, source, *args, extension="csv", encoding="utf-8"):
    path = tmp_path / f"jobs.{extension}"
    path.write_bytes(source.encode(encoding))
    output = tmp_path / "workflow.json"
    status = main(["import-gitlab", str(path), "--output", str(output), *args])
    return status, output


@pytest.mark.parametrize(("source", "diagnostic", "correction"), [
    (
        f"\njob,stage,Started At,started_at_utc,finished_at\nlint,test,{START},{START},{FINISH}\n",
        "line 2, column 'started_at_utc'",
        "Rename the intended header to 'started_at' or keep only one of 'Started At', 'started_at_utc'.",
    ),
    (
        f"\nName,NAME,stage,started_at,finished_at\ncompile,lint,build,{START},{FINISH}\n",
        "line 2, column 'NAME'",
        "Remove or rename the duplicate header at column 2.",
    ),
    (
        f"job,stage,started_at,Started At,finished_at,notes\n"
        f'compile,build,{START},,{FINISH},"Runner note\nsecond line"\n\n'
        f"lint,test,12/10/2026 09:00,{START},{FINISH},\n",
        "line 5, column 'started_at'",
        "Enter an ISO 8601 timestamp with a timezone",
    ),
    (
        f"job,stage,Started At,finished_at\ncompile,build,2026-12-10T09:00:00+00:60,{FINISH}\n",
        "line 2, column 'Started At'",
        "Enter an ISO 8601 timestamp with a timezone",
    ),
    (
        f"job,stage,started_at,finished_at,status,status\n"
        f"compile,build,{START},{FINISH},success,success\npublish,deploy,,,running,skipped\n",
        "line 1, column 'status'",
        "Remove or rename the duplicate header at column 6.",
    ),
    (
        f"job,stage,started_at,finished_at,Pipeline_ID\n"
        f"compile,build,{START},{FINISH},42\n"
        "publish,deploy,2026-12-10T09:01:00Z,2026-12-10T09:01:05Z,43\n",
        "line 3, column 'Pipeline_ID'",
        "Export jobs from only one pipeline",
    ),
    (
        f"job,stage,started_at,finished_at\ncompile,build,{START},{FINISH}\n"
        "publish,deploy,2026-12-10T09:00:09Z,2026-12-10T09:00:18Z\n",
        "line 3, column 'started_at'",
        "Use an explicit workflow for pipelines with cross-stage needs.",
    ),
    (
        f"job,stage,started_at,finished_at,Created At\ncompile,build,{START},{FINISH},1970-01-01T00:00:00Z\n",
        "line 2, column 'Created At'",
        "Check the creation and start timestamps.",
    ),
], ids=["ambiguous-header", "duplicate-header", "local-date", "invalid-offset", "duplicate-status",
        "mixed-pipelines", "overlapping-stages", "sentinel-date"])
def test_import_gitlab_locates_csv_errors(tmp_path, capsys, source, diagnostic, correction):
    status, output = _import(tmp_path, source)
    error = capsys.readouterr().err
    assert status == 2, error
    assert diagnostic in error
    assert correction in error
    assert not output.exists()


def test_import_gitlab_accepts_utf8_bom_in_jobs_json(tmp_path, capsys):
    status, output = _import(tmp_path, json.dumps([{
        "name": "lint", "stage": "test", "started_at": START, "finished_at": FINISH,
    }]), extension="json", encoding="utf-8-sig")

    assert status == 0, capsys.readouterr().err
    assert json.loads(output.read_text(encoding="utf-8"))["jobs"][0]["duration_ms"] == 12000


def test_import_gitlab_keeps_one_pipeline_with_an_unstarted_manual_job(tmp_path, capsys):
    status, output = _import(
        tmp_path,
        "job,stage,started_at,finished_at,status,pipeline_id\n"
        f"compile,build,{START},{FINISH},success,42\n"
        "publish,deploy,,,manual,42\n",
    )

    assert status == 0, capsys.readouterr().err
    assert [job["id"] for job in json.loads(output.read_text(encoding="utf-8"))["jobs"]] == ["compile"]


def test_import_gitlab_reads_job_status_from_a_reporting_csv(tmp_path, capsys):
    status, output = _import(
        tmp_path,
        "Job Name,Stage,Started At,Finished At,Job Status\n"
        f"build-index,build,{START},{FINISH},success\n"
        "backfill,publish,,,manual\n",
        "--target", "build-index",
    )

    assert status == 0, capsys.readouterr().err
    assert json.loads(output.read_text(encoding="utf-8"))["jobs"] == [
        {"id": "build-index", "duration_ms": 12000, "needs": [], "target": True},
    ]


def test_import_gitlab_rejects_mixed_pipeline_ids_from_a_reporting_csv(tmp_path, capsys):
    status, output = _import(
        tmp_path,
        "Job Name,Stage,Started At,Finished At,Pipeline ID\n"
        f"build-index,build,{START},{FINISH},8142\n"
        f"route-schema,build,{START},{FINISH},8143\n",
    )

    assert status == 2
    assert "line 3, column 'Pipeline ID': pipeline 8143 differs from pipeline 8142" in capsys.readouterr().err
    assert not output.exists()


def test_import_gitlab_reporting_headers_handle_bom_crlf_and_non_ascii_name(tmp_path, capsys):
    status, output = _import(
        tmp_path,
        "Job Name,Stage,Started At,Finished At,Job Status,Pipeline ID\r\n"
        f"build-r\u00e9seau,build,{START},{FINISH},success,0008142\r\n"
        "backfill,deploy,,,skipped,8142\r\n",
        "--target", "build-r\u00e9seau", encoding="utf-8-sig",
    )

    assert status == 0, capsys.readouterr().err
    assert json.loads(output.read_text(encoding="utf-8"))["jobs"] == [
        {"id": "build-rseau", "duration_ms": 12000, "needs": [], "target": True},
    ]


def test_import_gitlab_uses_exact_status_and_id_headers_even_with_conflicting_aliases(tmp_path, capsys):
    status, output = _import(
        tmp_path,
        "name,stage,started_at,finished_at,status,Job Status,JOB_STATUS,pipeline_id,Pipeline ID\n"
        f"compile,build,{START},{FINISH},success,skipped,manual,42,43\n"
        "backfill,deploy,,,manual,success,running,,44\n",
    )

    assert status == 0, capsys.readouterr().err
    assert [job["id"] for job in json.loads(output.read_text(encoding="utf-8"))["jobs"]] == ["compile"]


@pytest.mark.parametrize(("source", "diagnostic"), [
    (
        "name,stage,started_at,finished_at,status,Job Status\n"
        f"compile,build,{START},{FINISH},success,success\n"
        "backfill,deploy,,,,skipped\n",
        "line 3, column 'started_at': job 'backfill' has no timestamp",
    ),
    (
        "name,stage,started_at,finished_at,Job Status,JOB_STATUS\n"
        f"compile,build,{START},{FINISH},success,success\n",
        "line 1, column 'JOB_STATUS': ambiguous GitLab fields for 'status'",
    ),
    (
        "name,stage,started_at,finished_at,Job Status,Pipeline ID\n"
        f"compile,build,{START},{FINISH},success,42\n"
        "backfill,deploy,,,skipped,43\n",
        "line 3, column 'Pipeline ID': pipeline 43 differs from pipeline 42",
    ),
    (
        "name,stage,started_at,finished_at,Pipeline ID\n"
        f'compile,build,{START},{FINISH},"1,234"\n',
        "line 2, column 'Pipeline ID': invalid pipeline ID",
    ),
    (
        "name,stage,started_at,finished_at,Pipeline ID\n"
        f"compile,build,{START},{FINISH},\u0664\u0662\n",
        "line 2, column 'Pipeline ID': invalid pipeline ID",
    ),
], ids=["blank-exact-status", "ambiguous-status-aliases", "mixed-skipped-pipeline",
        "grouped-pipeline-id", "non-ascii-pipeline-id"])
def test_import_gitlab_reporting_headers_reject_ambiguous_or_invalid_input(tmp_path, capsys, source, diagnostic):
    status, output = _import(tmp_path, source)

    assert status == 2
    assert diagnostic in capsys.readouterr().err
    assert not output.exists()


def test_import_gitlab_rejects_long_malformed_pipeline_id_promptly(tmp_path):
    source = tmp_path / "jobs.csv"
    source.write_text(
        "name,stage,started_at,finished_at,Pipeline ID\n"
        f"compile,build,{START},{FINISH},{'7' * 100_000}x\n",
        encoding="utf-8",
    )
    output = tmp_path / "workflow.json"
    result = subprocess.run(
        [sys.executable, "-m", "gatecurve", "import-gitlab", str(source), "--output", str(output)],
        capture_output=True, text=True, timeout=15,
    )

    assert result.returncode == 2
    assert "line 2, column 'Pipeline ID': invalid pipeline ID" in result.stderr
    assert not output.exists()


@pytest.mark.parametrize(("jobs", "location", "correction"), [
    (
        [{"name": "lint", "stage": "test", "status": "canceled", "started_at": None, "finished_at": FINISH}],
        "line 2, job 1, column 'started_at'",
        "Re-export after jobs have finished or remove rows for jobs that never ran.",
    ),
    (
        [{"name": "lint", "stage": "test", "started_at": START, "finished_at": FINISH}] * 2,
        "line 8, job 2, column 'name'",
        "Export a single pipeline without retried jobs.",
    ),
], ids=["canceled-before-start", "retried-job"])
def test_import_gitlab_locates_json_job_errors(tmp_path, capsys, jobs, location, correction):
    status, output = _import(tmp_path, json.dumps(jobs, indent=2), extension="json")
    error = capsys.readouterr().err
    assert status == 2
    assert location in error
    assert correction in error
    assert not output.exists()


@pytest.mark.parametrize(("start", "finish", "runtime_ms", "queue_ms", "baseline", "estimate"), [
    ("20.100513", "40.102118", 20002, 5000, "40.102", "30.101"),
    ("15.100499", "15.100501", 0, 1, "15.101", "15.101"),
], ids=["fractional-release", "microsecond-runtime"])
def test_import_gitlab_rounds_runtime_and_preserves_rounded_finish(
    tmp_path, capsys, start, finish, runtime_ms, queue_ms, baseline, estimate,
):
    jobs = [
        {"name": "compile", "stage": "build", "started_at": START, "finished_at": "2026-12-10T09:00:15.100101Z"},
        {"name": "publish", "stage": "deploy", "started_at": f"2026-12-10T09:00:{start}Z",
         "finished_at": f"2026-12-10T09:00:{finish}Z"},
    ]
    status, output = _import(tmp_path, json.dumps(jobs), "--target", "publish", extension="json")

    assert status == 0, capsys.readouterr().err
    compile_job, publish = json.loads(output.read_text(encoding="utf-8"))["jobs"]
    assert compile_job["duration_ms"] == 15100
    assert publish == {
        "id": "publish", "duration_ms": runtime_ms, "needs": ["compile"], "target": True, "queue_ms": queue_ms,
    }
    assert main(["analyze", str(output), "--speedup", "2", "--output-dir", str(tmp_path / "report")]) == 0
    stdout = capsys.readouterr().out
    assert f"Modeled pipeline time: {baseline} s." in stdout
    assert f"At 2x speedup: {estimate} s," in stdout
