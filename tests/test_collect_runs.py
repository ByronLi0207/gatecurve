"""Check offline collection and commit-specific job preparation."""

import csv
import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest

from gatecurve.cli import main


EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "release-attempts"
FIRST_SHA = "a" * 40
SECOND_SHA = "b" * 40


def _read(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8-sig").splitlines() if line.strip()]


def _write(path, rows):
    path.write_text("\n\n" + "\n\n".join(map(json.dumps, rows)), encoding="utf-8-sig")


@pytest.fixture
def exports(tmp_path):
    listing = tmp_path / "list.jsonl"
    details = tmp_path / "details.jsonl"
    output = tmp_path / "month.jsonl"
    _write(listing, _read(EXAMPLE / listing.name))
    _write(details, _read(EXAMPLE / details.name))
    args = [
        "collect-runs", str(listing), str(details), "--repository", "fixture/release", "--workflow", "31001",
        "--from-date", "11/01/2026", "--through-date", "2026-11-30", "--output", str(output),
    ]
    return listing, details, output, args


def test_monthly_export_groups_commits_and_prepares_one_graph(exports, tmp_path, capsys):
    _, _, output, args = exports
    assert main([*args, "--format", "markdown"]) == 0
    stdout, stderr = capsys.readouterr()
    assert stdout.splitlines()[0] == "Collected 2 attempts across 2 commits. Excluded 2 attempts."
    assert "2026-11-01 through 2026-11-30, inclusive in UTC" in stdout
    assert f"| `{FIRST_SHA}` | 1 |" in stdout
    assert f"| `{SECOND_SHA}` | 1 |" in stdout
    assert "| 86001001 | 1 | No saved job details." in stdout
    assert "| 86001003 | 1 | Workflow conclusion" in stdout
    assert Path(stderr.strip().removeprefix("Saved run export: ")) == output
    first, second = _read(output)
    assert [(row["databaseId"], row["attempt"], row["headSha"]) for row in (first, second)] == [
        (86001001, 2, FIRST_SHA), (86001002, 1, SECOND_SHA),
    ]
    assert first["jobs"][0]["databaseId"] == 9281001
    assert first["url"].endswith("/86001001/attempts/2")
    assert second["createdAt"] == "2026-11-30T23:10:00Z"

    jobs_dir = tmp_path / "prepared"
    prepare = [
        "prepare-runs", str(output), "--workflow", str(EXAMPLE / "release.yml"), "--output-dir", str(jobs_dir),
    ]
    assert main(prepare) == 2
    assert "--head-sha" in capsys.readouterr().err
    assert not jobs_dir.exists()

    cache = tmp_path / "cache.csv"
    cache.write_text(
        " Run ID , Run attempt ,Job Name, Cache hit\n\n"
        "86001002,1,Verify image metadata,false\n86001001,2,Build container,true\n",
        encoding="utf-8-sig",
    )
    select = [*prepare, "--head-sha", FIRST_SHA.upper(), "--cache", str(cache)]
    assert main(select) == 0
    with (jobs_dir / "jobs.csv").open(encoding="utf-8-sig", newline="") as stream:
        build, gate = csv.DictReader(stream)
    assert (build["run_id"], build["run_attempt"], build["job_id"], build["cache_hit"]) == (
        "86001001", "2", "9281001", "true",
    )
    # Subtract the two seconds fields and add the 20 full minutes.
    assert float(build["wall_seconds"]) == pytest.approx(20 * 60 + 53.25 - 3)
    assert gate["job_name"] == "Promote gate"

    with cache.open("a", encoding="utf-8") as stream:
        stream.write("999,2,Build container,true\n")
    assert main(select) == 2
    stderr = capsys.readouterr().err
    assert str(cache) in stderr and "line 5, column 'job_name'" in stderr and "must match" in stderr


def test_collection_uses_utc_creation_date_workflow_and_saved_attempt_keys(exports, capsys):
    listing, details, output, args = exports
    in_window, failure, earlier = _read(listing)
    in_window["createdAt"] = "2026-12-01T00:10:00+01:00"
    earlier["createdAt"] = "2026-11-01T00:59:59+01:00"
    failure["workflowDatabaseId"] = 22
    _write(listing, [in_window, failure, earlier])
    detail_rows = _read(details)
    detail_rows.append({**detail_rows[0], "attempt": 2})
    _write(details, detail_rows)

    assert main(args) == 0
    stdout = capsys.readouterr().out.splitlines()
    assert stdout[0] == "Collected 1 attempt across 1 commit. Excluded 4 attempts."
    assert Path(stdout[1].removeprefix("Saved run export: ")) == output
    assert "Run 86001001, attempt 2: Run was created on 2026-10-31 UTC, outside the selected dates." in stdout
    assert "Run 86001003, attempt 1: Run belongs to workflow 22." in stdout
    assert any(line.startswith("Run 86001002, attempt 2: Attempt is absent") for line in stdout)
    assert [row["databaseId"] for row in _read(output)] == [86001002]


def test_collection_excludes_an_observed_partial_rerun(exports, capsys):
    listing, details, output, args = exports
    last_run = _read(listing)[-1]
    last_details = _read(details)[-1]
    original = {**last_details, "attempt": 1, "conclusion": "failure"}
    last_details["jobs"] = last_details["jobs"][1:]
    _write(listing, [last_run])
    _write(details, [original, last_details])

    assert main(args) == 0
    assert output.read_text(encoding="utf-8") == ""
    stdout = capsys.readouterr().out
    assert "Collected 0 attempts across 0 commits. Excluded 2 attempts." in stdout
    assert "Run 86001001, attempt 1: Workflow conclusion is 'failure'." in stdout
    assert "Run 86001001, attempt 2: Rerun is missing 'Build container' from attempt 1. Use a full rerun." in stdout


def test_prepare_checks_for_missing_jobs_when_original_attempt_was_not_saved(exports, tmp_path, capsys):
    listing, details, output, args = exports
    partial = _read(details)[-1]
    partial["jobs"] = partial["jobs"][1:]
    _write(listing, [_read(listing)[-1]])
    _write(details, [partial])
    assert main(args) == 0
    assert len(_read(output)) == 1

    prepared = tmp_path / "prepared"
    assert main([
        "prepare-runs", str(output), "--workflow", str(EXAMPLE / "release.yml"), "--output-dir", str(prepared),
    ]) == 2
    assert "missing archived display names: 'Build container'" in capsys.readouterr().err
    assert not prepared.exists()


@pytest.mark.parametrize(("field", "value", "repair"), [
    ("headSha", "c" * 40, "Re-export the exact attempt"),
    ("workflowDatabaseId", 900, "Re-export the exact attempt"),
    ("url", "https://example.invalid/fixture/other/actions/runs/86001002", "Re-export with --repo"),
    ("url", "https://wrong.invalid/fixture/release/actions/runs/86001002", "Re-export from the same host"),
])
def test_collection_rejects_mismatched_source_keys(exports, capsys, field, value, repair):
    _, details, output, args = exports
    rows = _read(details)
    rows[0][field] = value
    _write(details, rows)
    assert main(args) == 2
    error = capsys.readouterr().err
    assert f"{details}: line 3, column {field!r}" in error and repair in error
    assert not output.exists()


def test_run_list_error_explains_how_to_export_one_object_per_line(exports, capsys):
    listing, _, output, args = exports
    listing.write_text(json.dumps(_read(listing)), encoding="utf-8")
    assert main(args) == 2
    assert f"{listing}: line 1, column 1:" in (error := capsys.readouterr().err)
    assert "--jq '.[]'" in error
    assert not output.exists()


@pytest.mark.skipif(not shutil.which("sh") or not shutil.which("jq"), reason="The download example uses sh and jq.")
@pytest.mark.parametrize("mode", ["month", "capped"])
def test_documented_gh_export_saves_exact_attempts_and_reports_failures(tmp_path, capsys, mode):
    usage = (EXAMPLE.parents[1] / "docs" / "usage.md").read_text(encoding="utf-8")
    section = usage.split("### Save a run list and every attempt with gh\n", 1)[1]
    snippet = section.split("```sh\n", 1)[1].split("```", 1)[0].replace("repo=OWNER/REPO", "repo=fixture/release")
    fake_gh = r"""
gh() {
  printf '%s\n' "$*" >> gh-calls.txt
  case "$2" in
    list)
      if [ "$MODE" = capped ]; then
        awk 'NR == 1 { for (i = 1; i <= 1000; i++) print }' "$FIXTURE/list.jsonl"
      else
        cat "$FIXTURE/list.jsonl"
      fi
      ;;
    view)
      printf '%s %s\n' "$3" "$7" >> attempts.txt
      case "$3/$7" in
        86001001/1)
          printf '%s\n' '{"partial":true}'
          printf '%s\n' 'Fetch failed.' >&2
          return 1
          ;;
        86001003/1)
          jq -c 'select(.databaseId == 86001003) | .jobs=[]' "$FIXTURE/list.jsonl"
          ;;
        *)
          jq -c --arg id "$3" --arg attempt "$7" \
            'select((.databaseId | tostring) == $id and (.attempt | tostring) == $attempt)' \
            "$FIXTURE/details.jsonl"
          ;;
      esac
      ;;
    *) return 99 ;;
  esac
}
"""
    result = subprocess.run(
        [shutil.which("sh"), "-c", fake_gh + snippet], cwd=tmp_path,
        env={**os.environ, "FIXTURE": str(EXAMPLE), "MODE": mode}, capture_output=True, text=True,
    )
    calls = (tmp_path / "gh-calls.txt").read_text(encoding="utf-8").splitlines()
    assert calls[0].startswith(
        "run list --repo fixture/release --all --workflow release.yml --created 2026-11-01..2026-11-30 --limit 1000 "
    )
    assert result.returncode == 1
    details = tmp_path / "details.jsonl"
    if mode == "capped":
        assert result.stderr == "List reached 1,000 runs. Use shorter date windows.\n"
        assert len(calls) == 1
        assert not details.exists()
        return

    assert (tmp_path / "attempts.txt").read_text(encoding="utf-8").splitlines() == [
        "86001002 1", "86001003 1", "86001001 1", "86001001 2",
    ]
    assert result.stderr.splitlines() == ["Fetch failed.", "Could not export run 86001001, attempt 1."]
    assert [(row["databaseId"], row["attempt"], row["conclusion"]) for row in _read(details)] == [
        (86001002, 1, "success"), (86001003, 1, "failure"), (86001001, 2, "success"),
    ]

    assert main([
        "collect-runs", str(tmp_path / "list.jsonl"), str(details), "--repository", "fixture/release",
        "--workflow", "31001", "--from-date", "2026-11-01", "--through-date", "2026-11-30",
        "--output", str(tmp_path / "collected.jsonl"),
    ]) == 0
    stdout = capsys.readouterr().out
    assert "Collected 2 attempts across 2 commits. Excluded 2 attempts." in stdout
    assert "Run 86001003, attempt 1: Workflow conclusion is 'failure'." in stdout
