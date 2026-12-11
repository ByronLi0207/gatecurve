"""Exercise the one-command release handoff using local Git objects."""

import csv
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from gatecurve.cli import main


EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "release-attempts"
GIT = shutil.which("git")
pytestmark = pytest.mark.skipif(GIT is None, reason="Local workflow history requires Git.")


def _git(directory, *args, data=None):
    identity = {
        "GIT_AUTHOR_NAME": "Fixture", "GIT_AUTHOR_EMAIL": "fixture@example.invalid",
        "GIT_COMMITTER_NAME": "Fixture", "GIT_COMMITTER_EMAIL": "fixture@example.invalid",
        "GIT_AUTHOR_DATE": "2026-11-01T00:00:00Z", "GIT_COMMITTER_DATE": "2026-11-01T00:00:00Z",
    }
    result = subprocess.run(
        [GIT, "-C", str(directory), *args], input=data, capture_output=True, text=True, check=True,
        env={**os.environ, **identity, "GIT_DEFAULT_HASH": "sha1"},
    )
    return result.stdout.strip()


def _workflow_commit(directory, workflow, *parents):
    blob = _git(directory, "hash-object", "-w", "--stdin", data=workflow)
    workflows = _git(directory, "mktree", data=f"100644 blob {blob}\trelease.yml\n")
    github = _git(directory, "mktree", data=f"040000 tree {workflows}\tworkflows\n")
    root = _git(directory, "mktree", data=f"040000 tree {github}\t.github\n")
    return _git(directory, "commit-tree", root, "--no-gpg-sign", *parents, data="Synthetic release workflow\n")


def _read_jsonl(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8-sig").splitlines() if line]


def _write_jsonl(path, rows):
    path.write_text("\n" + "\n".join(map(json.dumps, rows)) + "\n", encoding="utf-8-sig")


@pytest.fixture
def handoff(tmp_path):
    worktree = tmp_path / "local history"
    worktree.mkdir()
    _git(worktree, "init", "--quiet")
    first = (EXAMPLE / "release.yml").read_text(encoding="utf-8")
    second = first.replace(
        "  promote:\n", "  verify:\n    name: Verify image metadata\n    needs: build\n  promote:\n"
    ).replace("    name: Promote gate\n    needs: build\n", "    name: Promote gate\n    needs: verify\n")
    first_sha = _workflow_commit(worktree, first)
    commits = {"a" * 40: first_sha, "b" * 40: _workflow_commit(worktree, second, "-p", first_sha)}

    workcopy = worktree / ".github" / "workflows" / "release.yml"
    workcopy.parent.mkdir(parents=True)
    workcopy.write_text("Uncommitted change\n", encoding="utf-8")
    listing, details = tmp_path / "list.jsonl", tmp_path / "details.jsonl"
    for export in (listing, details):
        rows = _read_jsonl(EXAMPLE / export.name)
        for row in rows:
            row["headSha"] = commits[row["headSha"]]
        _write_jsonl(export, rows)
    output = tmp_path / "month.csv"
    args = [
        "compare-monthly", str(listing), "--attempt-details", str(details),
        "--repository", "fixture/release", "--workflow", "31001",
        "--from-date", "11/01/2026", "--through-date", "2026-11-30",
        "--git-worktree", str(worktree), "--workflow-file", ".github/workflows/release.yml",
        "--finish-at", "Promote gate", "--scenario", "Cache", "2", "Build container",
        "--scenario", "Faster gate", "1.25", "Promote gate", "--output", str(output), "--format", "markdown",
    ]
    return listing, details, output, args


def test_monthly_handoff_reads_exact_git_revisions_and_merges_selection_into_report(handoff, tmp_path, capsys):
    _, details, output, args = handoff
    cache = tmp_path / "cache.csv"
    cache.write_text(
        ' Run ID ,Run Attempt , Job NAME , CACHE HIT\n\n'
        '"86,001,001",2,Build container,true\n86001003,1,Build container,false\n',
        encoding="utf-8-sig",
    )
    before = set(tmp_path.iterdir())
    assert main([*args, "--cache", str(cache), "--cache-job", "Build container"]) == 0
    stdout, stderr = capsys.readouterr()
    assert stdout.splitlines()[0] == "Lowest modeled P90 by workflow group for Promote gate: Cache in 2."
    assert "Compared 2 attempts across 2 commits and 2 workflow groups." in stdout
    assert "Excluded 2 attempts." in stdout
    assert all(stdout.count(name) == 1 for name in ("list.jsonl", "details.jsonl", "cache.csv"))
    assert "2026-11-01 through 2026-11-30, inclusive in UTC" in stdout
    assert "| 86001001 | 1 | No saved job details." in stdout
    assert "| 86001003 | 1 | Workflow conclusion" in stdout
    assert Path(stderr.strip().removeprefix("Saved monthly comparison: ")) == output
    assert set(tmp_path.iterdir()) - before == {output}
    assert output.read_bytes().startswith(b"\xef\xbb\xbf")
    with output.open(encoding="utf-8-sig", newline="") as stream:
        rows = {row["Run ID"]: row for row in csv.DictReader(stream)}
    source = {str(row["databaseId"]): row for row in _read_jsonl(details)}
    assert set(rows) == set(source) == {"86001001", "86001002"}
    for run_id, row in rows.items():
        assert row["Commit SHA"] == source[run_id]["headSha"]
        assert row["Run attempt"] == str(source[run_id]["attempt"])
        assert row["Run URL"] == source[run_id]["url"] + f"/attempts/{row['Run attempt']}"
    first, second = rows["86001001"], rows["86001002"]
    assert first["Workflow group"] != second["Workflow group"]
    assert first["Cache hit"] == "Yes"
    assert second["Cache hit"] == "Unknown"
    # The first revision has a serial build and gate. The next adds an 18 s verify job.
    assert float(first["Modeled baseline (s)"]) == pytest.approx(1250.25 + 5)
    assert float(first["Scenario Cache gate time (s)"]) == pytest.approx(1250.25 / 2 + 5)
    assert float(second["Modeled baseline (s)"]) == pytest.approx(1200 + 18 + 5)
    assert float(second["Scenario Cache gate time (s)"]) == pytest.approx(1200 / 2 + 18 + 5)


def test_missing_local_commit_names_original_detail_line_and_fix(handoff, capsys):
    listing, details, output, args = handoff
    missing = "f" * 40
    for path in (listing, details):
        rows = _read_jsonl(path)
        rows[0]["headSha"] = missing
        _write_jsonl(path, rows)
    assert main(args) == 2
    stdout, stderr = capsys.readouterr()
    assert not stdout
    assert f"{details}: line 2, column 'headSha'" in stderr
    assert missing in stderr and "commit" in stderr and "local" in stderr
    assert not output.exists()


def test_combined_selection_requires_dates_and_protects_inputs(handoff, capsys):
    listing, _, output, args = handoff
    start = args.index("--from-date")
    assert main(args[:start] + args[start + 2:]) == 2
    assert "Supply --from-date with --attempt-details" in capsys.readouterr().err
    assert not output.exists()

    export = listing.read_bytes()
    args[args.index("--output") + 1] = str(listing)
    assert main(args) == 2
    assert "would overwrite an input file" in capsys.readouterr().err
    assert listing.read_bytes() == export


def test_git_history_can_compare_already_selected_attempts(handoff, capsys):
    _, details, output, args = handoff
    direct = ["compare-monthly", str(details), *args[args.index("--git-worktree"):]]
    assert main(direct) == 0
    stdout, stderr = capsys.readouterr()
    assert "Cache in 2." in stdout
    assert "Run creation dates" not in stdout and "Why it was excluded" not in stdout
    assert Path(stderr.strip().removeprefix("Saved monthly comparison: ")) == output


def test_empty_month_names_exclusions_without_writing_comparison(handoff, capsys):
    _, _, output, args = handoff
    args[args.index("--from-date") + 1] = "2026-12-01"
    args[args.index("--through-date") + 1] = "2026-12-31"
    assert main(args) == 2
    stdout, stderr = capsys.readouterr()
    assert not stdout
    assert "No successful complete attempts match the monthly selection." in stderr
    assert "Excluded 4 attempts." in stderr
    assert "| 86001003 | 1 | Run was created on 2026-11-20 UTC, outside the selected dates." in stderr
    assert not output.exists()
