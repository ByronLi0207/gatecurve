from fractions import Fraction
import json
import os
from pathlib import Path

import pytest

from gatecurve.actions import draft_plan, import_actions, import_actions_with_provenance
from gatecurve.cli import main
from gatecurve.core import Job, Workflow, sweep
from gatecurve.formats import read_json


PLAN = {
    "schema_version": 1,
    "reviewed": True,
    "jobs": [
        {"id": "lint", "name": "Lint", "target": True},
        {"id": "tests", "name": "Run tests (linux)", "needs": ["lint"]},
    ]
}


def row(name, job_id, started, completed, **fields):
    return {
        "id": job_id,
        "run_id": 12,
        "name": name,
        "status": "completed",
        "conclusion": "success",
        "started_at": started,
        "completed_at": completed,
        **fields,
    }


LINT = row("Lint", 31, "2026-01-01T23:59:59.999Z", "2026-01-02T00:00:00.002Z")
TESTS = row(
    "Run tests (linux)",
    32,
    "2026-01-01T16:00:01.1-08:00",
    "2026-01-02T00:00:03Z",
)


def test_import_joins_exact_names_to_declared_ids_and_keeps_dependencies():
    actual = import_actions(PLAN, {"total_count": 2, "jobs": [TESTS, LINT]})

    assert actual == Workflow(
        (Job("lint", 3, (), True), Job("tests", 1900, ("lint",), False))
    )


def test_import_accepts_all_pages_in_either_order():
    pages = [
        {"total_count": 2, "jobs": [TESTS]},
        {"total_count": 2, "jobs": [LINT]},
    ]

    assert import_actions(PLAN, pages) == Workflow(
        (Job("lint", 3, (), True), Job("tests", 1900, ("lint",), False))
    )


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ([], "page"),
        ({"total_count": 2, "jobs": [LINT]}, "incomplete"),
        ({"total_count": True, "jobs": [LINT]}, "total_count"),
        (
            [{"total_count": 2, "jobs": [LINT]}, {"total_count": 3, "jobs": [TESTS]}],
            "total_count",
        ),
        ({"total_count": 2, "jobs": [LINT, LINT]}, "job id"),
        ({"total_count": 2, "jobs": [LINT, {**TESTS, "name": "Lint"}]}, "name"),
        ({"total_count": 2, "jobs": [LINT, {**TESTS, "run_id": 15}]}, "run id"),
        (
            {"total_count": 2, "jobs": [{**LINT, "run_attempt": 1}, {**TESTS, "run_attempt": 2}]},
            "attempt",
        ),
        (
            {"total_count": 2, "jobs": [LINT, {**TESTS, "run_attempt": 1}]},
            "attempt",
        ),
        ({"total_count": 1, "jobs": [LINT]}, "missing"),
        ({"total_count": 2, "jobs": [LINT, {**TESTS, "name": "Run tests"}]}, "unexpected"),
        ({"total_count": 2, "jobs": [LINT, {**TESTS, "conclusion": "skipped"}]}, "completed successfully"),
        ({"total_count": 2, "jobs": [LINT, {**TESTS, "conclusion": "failure"}]}, "completed successfully"),
        ({"total_count": 2, "jobs": [LINT, {**TESTS, "status": "in_progress"}]}, "completed successfully"),
    ],
)
def test_import_rejects_unclear_archives(payload, message):
    with pytest.raises(ValueError, match=message):
        import_actions(PLAN, payload)


def test_import_command_identifies_a_skipped_job_and_suggests_another_attempt(tmp_path, capsys):
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps(PLAN), encoding="utf-8")
    capture = tmp_path / "capture.json"
    skipped = {**TESTS, "conclusion": "skipped", "started_at": None, "completed_at": None}
    capture.write_text(json.dumps({"total_count": 2, "jobs": [LINT, skipped]}), encoding="utf-8")
    output = tmp_path / "workflow.json"

    assert main(["import-actions", str(plan), str(capture), "--output", str(output)]) == 2
    error = capsys.readouterr().err
    assert "Run tests (linux)" in error
    assert "conclusion 'skipped'" in error
    assert "Choose an attempt where every job completed successfully" in error
    assert not output.exists()


@pytest.mark.parametrize("alias", ["case", "hardlink"])
def test_import_command_preserves_inputs_when_output_aliases_the_plan(tmp_path, monkeypatch, capsys, alias):
    monkeypatch.chdir(tmp_path)
    plan = Path("Plan.json")
    original = json.dumps(PLAN).encode("utf-8")
    plan.write_bytes(original)
    Path("capture.json").write_text(json.dumps({"total_count": 2, "jobs": [LINT, TESTS]}), encoding="utf-8")
    output = Path("PLAN.JSON" if alias == "case" else "linked-plan.json")
    if alias == "hardlink":
        os.link(plan, output)
    aliases_plan = output.exists()

    result = main(["import-actions", str(plan), "capture.json", "--output", str(output)])

    assert plan.read_bytes() == original
    if aliases_plan:
        assert result == 2
        assert output.read_bytes() == original
        error = capsys.readouterr().err
        assert "overwrite an input" in error
        assert str(plan) in error and str(output) in error
    else:
        assert result == 0
        assert set(read_json(output)) == {"jobs"}


@pytest.mark.parametrize("alias", ["case", "hardlink"])
def test_import_command_rejects_workflow_and_provenance_paths_for_the_same_file(tmp_path, monkeypatch, capsys, alias):
    monkeypatch.chdir(tmp_path)
    Path("plan.json").write_text(json.dumps(PLAN), encoding="utf-8")
    Path("capture.json").write_text(json.dumps({"total_count": 2, "jobs": [LINT, TESTS]}), encoding="utf-8")
    output = Path("workflow.json")
    sidecar = Path("WORKFLOW.JSON" if alias == "case" else "linked-workflow.json")
    if alias == "hardlink":
        output.write_bytes(b"existing")
        os.link(output, sidecar)
    aliases_output = alias == "hardlink" or Path("PLAN.JSON").exists()

    result = main([
        "import-actions", "plan.json", "capture.json",
        "--output", str(output), "--provenance-output", str(sidecar),
    ])

    if aliases_output:
        assert result == 2
        error = capsys.readouterr().err
        assert "same file" in error
        assert str(output) in error and str(sidecar) in error
        if alias == "hardlink":
            assert output.read_bytes() == sidecar.read_bytes() == b"existing"
        else:
            assert not output.exists() and not sidecar.exists()
    else:
        assert result == 0
        assert set(read_json(output)) == {"jobs"}
        assert read_json(sidecar)["run_id"] == 12


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("started_at", None, "started_at"),
        ("started_at", "2026-01-01T23:59:59", "timezone"),
        ("started_at", "2026-02-30T23:59:59Z", "started_at"),
        ("completed_at", "2026-01-01T23:59:59.998Z", "before"),
        ("completed_at", "2026-01-02T00:00:00.000001Z", "whole milliseconds"),
    ],
)
def test_import_rejects_invalid_intervals(field, value, message):
    with pytest.raises(ValueError, match=message):
        import_actions(PLAN, {"total_count": 2, "jobs": [{**LINT, field: value}, TESTS]})


def test_import_accepts_zero_and_millisecond_exact_duration_with_microsecond_timestamps():
    first = {
        **LINT,
        "started_at": "2026-01-02T00:00:01.000001Z",
        "completed_at": "2026-01-02T00:00:01.000001Z",
    }
    second = {
        **TESTS,
        "started_at": "2026-01-02T00:00:01.000001Z",
        "completed_at": "2026-01-02T00:00:01.017001Z",
    }

    workflow = import_actions(PLAN, {"total_count": 2, "jobs": [first, second]})

    assert [job.duration_ms for job in workflow.jobs] == [0, 17]


@pytest.mark.parametrize(
    ("jobs", "message"),
    [
        ([], "nonempty"),
        ([{"id": "lint", "name": "Lint", "target": 1}, PLAN["jobs"][1]], "target"),
        ([{"id": "lint", "name": "Lint", "need": ["tests"]}, PLAN["jobs"][1]], "unknown"),
        ([{"id": "lint", "name": "Lint", "needs": "tests"}, PLAN["jobs"][1]], "needs"),
        ([{"id": "lint", "name": "Lint", "needs": ["lost"]}, PLAN["jobs"][1]], "unknown"),
        ([{"id": "lint", "name": "Lint", "needs": ["tests"]}, PLAN["jobs"][1]], "cycle"),
        ([PLAN["jobs"][0], {**PLAN["jobs"][1], "id": "lint"}], "duplicate job ID"),
        ([PLAN["jobs"][0], {**PLAN["jobs"][1], "name": "Lint"}], "duplicate plan job name"),
        ([PLAN["jobs"][0], {**PLAN["jobs"][1], "needs": ["lint", "lint"]}], "duplicate dependency"),
    ],
)
def test_import_rejects_invalid_plans(jobs, message):
    with pytest.raises(ValueError, match=message):
        import_actions({**PLAN, "jobs": jobs}, {"total_count": 2, "jobs": [LINT, TESTS]})


def test_import_accepts_an_attempt_manifest_with_only_some_row_attempt_fields():
    pages = [
        {"total_count": 2, "jobs": [{**TESTS, "run_attempt": 4}]},
        {"total_count": 2, "jobs": [LINT]},
    ]
    capture = {"run_id": 12, "run_attempt": 4, "pages": pages}

    assert import_actions(PLAN, capture) == Workflow(
        (Job("lint", 3, (), True), Job("tests", 1900, ("lint",), False))
    )


@pytest.mark.parametrize(
    ("manifest_changes", "test_row_changes", "message"),
    [
        ({"run_id": 13}, {}, "manifest run id"),
        ({}, {"run_attempt": 3}, "manifest run attempt"),
        ({"run_attempt": 0}, {}, "positive integer"),
        ({"run_id": True}, {}, "positive integer"),
        ({"run_number": 10}, {}, "manifest"),
        ({"pages": {"total_count": 2, "jobs": [LINT, TESTS]}}, {}, "pages"),
    ],
)
def test_import_rejects_invalid_or_conflicting_manifests(manifest_changes, test_row_changes, message):
    capture = {
        "run_id": 12,
        "run_attempt": 4,
        "pages": [{"total_count": 2, "jobs": [LINT, {**TESTS, **test_row_changes}]}],
        **manifest_changes,
    }

    with pytest.raises(ValueError, match=message):
        import_actions(PLAN, capture)


def test_import_rejects_start_before_declared_prerequisite_finishes():
    overlap = {**TESTS, "started_at": "2026-01-01T16:00:00.001-08:00"}
    pages = [{"total_count": 2, "jobs": [overlap, LINT]}]

    with pytest.raises(ValueError, match=r"tests.*before.*lint"):
        import_actions(PLAN, pages)


def test_import_accepts_a_start_at_the_same_instant_as_a_prerequisite_finish():
    just_after = {**TESTS, "started_at": "2026-01-01T16:00:00.002-08:00"}

    actual = import_actions(PLAN, {"total_count": 2, "jobs": [just_after, LINT]})

    assert actual.jobs[1].duration_ms == 2998


def test_black_case_switches_between_two_real_matrix_cells():
    example = Path(__file__).resolve().parents[1] / "examples" / "real-actions"
    workflow, provenance = import_actions_with_provenance(
        read_json(example / "plan.json"), read_json(example / "capture.json")
    )
    plateau, baseline = sweep(workflow)

    assert len(workflow.jobs) == 28
    assert provenance["run_id"] == 46072515738
    assert provenance["run_attempt"] == 1
    assert provenance["observed_span_ms"] == 295_000
    assert provenance["job_labels"][baseline.path[0]] == "test (3.11, windows-11-arm)"
    assert plateau.hi == baseline.lo == Fraction(90, 139)
    assert plateau.fixed_ms == 193_000
    assert baseline.fixed_ms + baseline.targeted_ms == 291_000
    assert plateau.path == ("test-3.11-windows-latest", "coveralls-finish")
    assert baseline.path == ("test-3.11-windows-11-arm", "coveralls-finish")


def test_black_plan_matches_the_pinned_workflows_static_matrix_and_needs():
    # Pinned source in examples/real-actions/README.md at commit 573c81eb.
    # The archived successful push ran the three job groups declared there.
    runners = ("ubuntu-latest", "macos-latest", "windows-latest", "windows-11-arm")
    python_versions = ("3.11", "3.12", "3.13", "3.14", "3.15", "pypy3.12")
    test_cells = {
        f"test ({version}, {runner})"
        for version in python_versions
        for runner in runners
        if (version, runner) != ("pypy3.12", "windows-11-arm")
    }
    uvloop_cells = {f"uvloop ({runner})" for runner in runners}
    expected = {name: set() for name in test_cells | uvloop_cells}
    expected["coveralls-finish"] = test_cells

    example = Path(__file__).resolve().parents[1] / "examples" / "real-actions"
    plan = read_json(example / "plan.json")["jobs"]
    names_by_id = {job["id"]: job["name"] for job in plan}
    actual = {
        job["name"]: {names_by_id[need] for need in job.get("needs", [])}
        for job in plan
    }

    assert actual == expected


def test_draft_plan_copies_exact_names_in_numeric_id_order():
    display_name = "  Tests / Linux (3.9)  "
    second = {**TESTS, "id": 2, "name": display_name}
    pages = [{"total_count": 2, "jobs": [job]} for job in (LINT, second)]
    expected = {
        "schema_version": 1,
        "reviewed": False,
        "jobs": [
            {"id": "job-2", "name": display_name, "needs": [], "target": False},
            {"id": "job-31", "name": "Lint", "needs": [], "target": False},
        ]
    }

    assert draft_plan(pages) == expected
    assert draft_plan(pages[::-1]) == expected


def test_generated_plan_cannot_be_imported_until_dependencies_and_targets_are_reviewed():
    archive = {"total_count": 2, "jobs": [LINT, TESTS]}
    plan = draft_plan(archive)

    with pytest.raises(ValueError, match="reviewed"):
        import_actions(plan, archive)

    plan["reviewed"] = True
    assert import_actions(plan, archive) == Workflow((Job("job-31", 3), Job("job-32", 1900)))


@pytest.mark.parametrize("value", [None, 1, "true", []])
def test_reviewed_flag_requires_boolean_true(value):
    plan = {**PLAN, "reviewed": value}

    with pytest.raises(ValueError, match="reviewed"):
        import_actions(plan, {"total_count": 2, "jobs": [LINT, TESTS]})


@pytest.mark.parametrize(
    ("capture", "message"),
    [
        ({"total_count": 0, "jobs": []}, "at least one archived job"),
        ({"total_count": 2, "jobs": [LINT]}, "incomplete"),
        ({"total_count": 2, "jobs": [LINT, {**TESTS, "name": "Lint"}]}, "duplicate archived job name"),
        ({"total_count": 2, "jobs": [LINT, {**TESTS, "conclusion": "skipped"}]}, "completed successfully"),
        (
            {"total_count": 2, "jobs": [{**LINT, "run_attempt": 1}, {**TESTS, "run_attempt": 2}]},
            "attempt",
        ),
    ],
)
def test_draft_plan_rejects_ambiguous_or_unsupported_jobs(capture, message):
    with pytest.raises(ValueError, match=message):
        draft_plan(capture)


@pytest.mark.parametrize(
    ("row_attempt", "manifest_attempt", "expected_attempt"),
    [(None, None, None), (2, None, 2), (None, 4, 4)],
)
def test_import_reports_run_attempt_and_observed_span(row_attempt, manifest_attempt, expected_attempt):
    rows = [TESTS, LINT]
    if row_attempt is not None:
        rows = [{**job, "run_attempt": row_attempt} for job in rows]
    page = {"total_count": 2, "jobs": rows}
    archive = page if manifest_attempt is None else {
        "run_id": 12, "run_attempt": manifest_attempt, "pages": [page],
    }

    workflow, provenance = import_actions_with_provenance(PLAN, archive)

    assert workflow == import_actions(PLAN, page)
    assert provenance == {
        "run_id": 12,
        "run_attempt": expected_attempt,
        "observed_span_ms": 3001,
        "job_labels": {"lint": "Lint", "tests": "Run tests (linux)"},
    }


def test_import_provenance_keeps_exact_labels_for_scaffolded_job_ids():
    display_name = "  Tests / Linux (3.9)  "
    archive = {"total_count": 2, "jobs": [LINT, {**TESTS, "name": display_name}]}
    plan = draft_plan(archive)
    plan["reviewed"] = True

    _, provenance = import_actions_with_provenance(plan, archive)

    assert provenance["job_labels"] == {"job-31": "Lint", "job-32": display_name}


def test_observed_span_preserves_exact_fractional_milliseconds():
    first = {
        **LINT,
        "started_at": "2026-01-01T23:59:59.999001Z",
        "completed_at": "2026-01-02T00:00:00.002001Z",
    }

    workflow, provenance = import_actions_with_provenance(PLAN, {"total_count": 2, "jobs": [first, TESTS]})

    assert [job.duration_ms for job in workflow.jobs] == [3, 1900]
    assert provenance["observed_span_ms"] == "3000999/1000"


@pytest.mark.parametrize("field", ["schema_version", "reviewed"])
def test_deleting_a_required_plan_field_blocks_import(field):
    payload = {"total_count": 2, "jobs": [LINT, TESTS]}
    plan = draft_plan(payload)
    plan["reviewed"] = True
    del plan[field]
    with pytest.raises(ValueError, match=field):
        import_actions(plan, payload)
