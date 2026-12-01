"""Exercise offline topology hints against successful archived jobs."""

from copy import deepcopy
from pathlib import Path

import pytest

from gatecurve.actions import draft_plan
from gatecurve.actions_topology import infer_draft_plan
from gatecurve.formats import read_json


def archive(*names):
    return {
        "total_count": len(names),
        "jobs": [
            {
                "id": index,
                "run_id": 25,
                "name": name,
                "status": "completed",
                "conclusion": "success",
                "started_at": "2026-11-27T21:47:09Z",
                "completed_at": "2026-11-27T21:47:09Z",
            }
            for index, name in enumerate(names, start=1)
        ],
    }


def test_infer_populates_all_matrix_parents_and_preserves_archive_ids():
    workflow = {
        "jobs": {
            "lint": {"name": "Lint checks"},
            "test": {
                "strategy": {"matrix": {"python": ["3.11", "3.13"], "os": ["linux", "macOS"]}},
                "needs": "lint",
            },
            "finish": {"needs": ["lint", "test"]},
        },
    }
    capture = archive(
        "finish", "test (3.11, macOS)", "Lint checks", "test (3.13, macOS)",
        "test (3.13, linux)", "test (3.11, linux)",
    )

    plan, warnings = infer_draft_plan(workflow, capture)

    assert warnings == ()
    assert plan["reviewed"] is False
    assert [job["name"] for job in plan["jobs"]] == [job["name"] for job in capture["jobs"]]
    assert [job["needs"] for job in plan["jobs"]] == [
        ["job-2", "job-3", "job-4", "job-5", "job-6"],
        ["job-3"],
        [],
        ["job-3"],
        ["job-3"],
        ["job-3"],
    ]
    assert not any(job["target"] for job in plan["jobs"])


def test_matrix_hints_expand_exclude_and_ordered_include_into_custom_names():
    workflow = {
        "jobs": {
            "build": {
                "name": "Build ${{ matrix.os }} ${{ matrix.version }} ${{ matrix.label }}",
                "strategy": {
                    "matrix": {
                        "os": ["linux", "windows"],
                        "version": [1, 2],
                        "exclude": [{"os": "windows", "version": 1}],
                        "include": [
                            {"label": "default"},
                            {"os": "linux", "label": "primary"},
                            {"os": "windows", "version": 1, "label": "restored"},
                            {"os": "macOS", "version": 3, "label": "added"},
                        ],
                    },
                },
            },
            "gate": {"name": "Complete", "needs": "build"},
        },
    }
    capture = archive(
        "Complete", "Build linux 1 primary", "Build linux 2 primary",
        "Build windows 2 default", "Build windows 1 restored", "Build macOS 3 added",
    )

    plan, warnings = infer_draft_plan(workflow, capture)

    assert warnings == ()
    assert plan["jobs"][0]["needs"] == ["job-2", "job-3", "job-4", "job-5", "job-6"]


def test_include_only_matrix_provides_members_for_fan_in():
    workflow = {
        "jobs": {
            "matrix": {
                "name": "test ${{matrix.platform}}",
                "strategy": {"matrix": {"include": [{"platform": "A"}, {"platform": "B"}]}},
            },
            "join": {"needs": "matrix"},
        },
    }

    plan, warnings = infer_draft_plan(workflow, archive("test B", "join", "test A"))

    assert warnings == ()
    assert plan["jobs"][1]["needs"] == ["job-1", "job-3"]


def test_literal_black_topology_matches_the_bundled_reviewed_plan():
    # Topology fields of the pinned workflow linked in examples/real-actions/README.md.
    platforms = ["ubuntu-latest", "macos-latest", "windows-latest", "windows-11-arm"]
    workflow = {
        "jobs": {
            "test": {"strategy": {"matrix": {
                "python-version": ["3.11", "3.12", "3.13", "3.14", "3.15", "pypy3.12"],
                "os": platforms,
                "exclude": [{"os": "windows-11-arm", "python-version": "pypy3.12"}],
            }}},
            "coveralls-finish": {"needs": "test"},
            "uvloop": {"strategy": {"matrix": {"os": platforms}}},
        },
    }
    case = Path(__file__).resolve().parents[1] / "examples" / "real-actions"
    plan, warnings = infer_draft_plan(workflow, read_json(case / "capture.json"))
    reviewed = read_json(case / "plan.json")

    def dependencies_by_display_name(plan):
        names = {job["id"]: job["name"] for job in plan["jobs"]}
        return {
            job["name"]: {names[need] for need in job.get("needs", [])}
            for job in plan["jobs"]
        }

    assert warnings == ()
    assert plan["reviewed"] is False
    assert dependencies_by_display_name(plan) == dependencies_by_display_name(reviewed)


@pytest.mark.parametrize(
    ("source_job", "display_names", "message"),
    [
        ({"name": "${{ github.ref }}"}, ("one", "join"), "unsupported expressions"),
        (
            {"strategy": {"matrix": "${{ fromJSON(inputs.matrix) }}"}},
            ("one", "join"),
            "literal matrix",
        ),
        ({"uses": "example/repo/.github/workflows/jobs.yml@v1"}, ("one", "join"), "reusable"),
        ({"name": "join"}, ("one", "join"), "ambiguous"),
        (
            {"strategy": {"matrix": {"os": ["linux", "windows"]}}},
            ("one (linux)", "join"),
            "missing archived",
        ),
        ({}, ("one", "join", "extra"), "unmatched archived"),
    ],
)
def test_unresolved_job_identity_leaves_all_hint_edges_empty(source_job, display_names, message):
    workflow = {"jobs": {"one": source_job, "join": {"needs": "one"}}}
    capture = archive(*display_names)

    plan, warnings = infer_draft_plan(workflow, capture)

    assert plan == draft_plan(capture)
    assert any(message in warning for warning in warnings)


def test_dynamic_or_unknown_needs_is_reported_without_suppressing_other_jobs():
    workflow = {
        "jobs": {
            "prepare": {},
            "static": {"needs": "prepare"},
            "dynamic": {"needs": "${{ inputs.prerequisite }}"},
            "unknown": {"needs": ["prepare", "missing"]},
        },
    }

    plan, warnings = infer_draft_plan(workflow, archive("prepare", "static", "dynamic", "unknown"))

    assert [job["needs"] for job in plan["jobs"]] == [[], ["job-1"], [], []]
    assert any("dynamic" in warning and "literal" in warning for warning in warnings)
    assert any("unknown" in warning and "missing" in warning for warning in warnings)


def test_cycle_in_static_needs_withholds_hints_without_mutating_workflow():
    workflow = {"jobs": {"one": {"needs": "two"}, "two": {"needs": "one"}}}
    original = deepcopy(workflow)

    plan, warnings = infer_draft_plan(workflow, archive("one", "two"))

    assert [job["needs"] for job in plan["jobs"]] == [[], []]
    assert any("cycle" in warning for warning in warnings)
    assert workflow == original


def test_bounded_matrix_rejects_more_than_256_combinations():
    workflow = {"jobs": {"test": {"strategy": {"matrix": {"axis": list(range(257))}}}}}

    plan, warnings = infer_draft_plan(workflow, archive("test (0)"))

    assert plan["jobs"][0]["needs"] == []
    assert any("256" in warning for warning in warnings)
