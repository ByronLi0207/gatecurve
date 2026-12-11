"""Run the supported entry point as a separate process."""

import csv
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def run(*args, io_encoding="utf-8"):
    return subprocess.run(
        [sys.executable, "-m", "gatecurve", *(str(arg) for arg in args)],
        cwd=ROOT,
        capture_output=True,
        encoding=io_encoding,
        env={**os.environ, "PYTHONIOENCODING": io_encoding},
        check=False,
    )


def test_analyze_help_lists_actions_provenance():
    result = run("analyze", "--help")
    assert result.returncode == 0, result.stderr
    assert "--provenance" in result.stdout
    assert "observed job span" in result.stdout


@pytest.mark.parametrize(("suffix", "baseline", "estimate", "name_field"), [
    ("json", "58", "48", "name"),
    ("csv", "53", "43", "job"),
])
def test_import_gitlab_infers_stage_dependencies_from_an_unedited_jobs_export(
    tmp_path, suffix, baseline, estimate, name_field,
):
    jobs = [
        ("publish", "deploy", "00:00:52", "00:00:58"),
        ("test: [3.12]", "test", "00:00:25", "00:00:45"),
        ("lint", "test", "00:00:19", "00:00:33"),
        ("compile", "build", "00:00:05", "00:00:19"),
    ]

    def timestamp(clock):
        return f"2026-12-11T{clock}Z"

    source = tmp_path / f"jobs.{suffix}"
    if suffix == "json":
        source.write_text(json.dumps([
            {"name": name, "job": "unused alias", "stage": stage, "created_at": timestamp("00:00:00"),
             "started_at": timestamp(start), "finished_at": timestamp(finish), "duration": 0}
            for name, stage, start, finish in jobs
        ]), encoding="utf-8")
    else:
        with source.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["job", "stage", "started_at", "finished_at", "Runner"])
            writer.writerows((name, stage, timestamp(start), timestamp(finish), "shared")
                             for name, stage, start, finish in jobs)

    output = tmp_path / "workflow.json"
    imported = run("import-gitlab", source, "--target", "test: [3.12]", "--output", output)
    assert imported.returncode == 0, imported.stderr
    assert "stages build > test > deploy" in imported.stdout
    assert f"Fields used: {name_field}, stage," in imported.stdout

    workflow = {job["id"]: job for job in json.loads(output.read_text(encoding="utf-8"))["jobs"]}
    assert workflow["test:3.12"]["needs"] == workflow["lint"]["needs"] == ["compile"]
    assert workflow["test:3.12"]["target"] is True
    assert workflow["test:3.12"]["queue_ms"] == 6000
    assert workflow["publish"]["needs"] == ["lint", "test:3.12"]

    analysis = run("analyze", output, "--speedup", "2", "--output-dir", tmp_path / "report")
    assert analysis.returncode == 0, analysis.stderr
    assert f"Modeled pipeline time: {baseline} s." in analysis.stdout
    assert f"At 2x speedup: {estimate} s, saving 10 s." in analysis.stdout


@pytest.mark.parametrize(("encoding", "printed_stage"), [
    ("utf-8", "release-\u03bb"),
    ("cp1252", r"release-\u03bb"),
])
def test_import_gitlab_prints_stage_in_configured_output_encoding(tmp_path, encoding, printed_stage):
    source = tmp_path / "jobs.csv"
    source.write_text(
        "job,stage,started_at,finished_at\n"
        "lint,release-\u03bb,2026-12-11T15:00:00Z,2026-12-11T15:00:02Z\n",
        encoding="utf-8",
    )
    output = tmp_path / "workflow.json"

    imported = run("import-gitlab", source, "--output", output, io_encoding=encoding)

    assert imported.returncode == 0, imported.stderr
    assert f"using stages {printed_stage}." in imported.stdout
    assert "Fields used: job, stage, started_at, finished_at." in imported.stdout
    assert json.loads(output.read_text(encoding="utf-8"))["jobs"][0]["duration_ms"] == 2000


@pytest.mark.parametrize("command", [("demo",), ("analyze", ROOT / "examples" / "release-workflow.csv")])
def test_default_analysis_writes_only_the_report_it_prints(tmp_path, command):
    output = tmp_path / "out"
    result = run(*command, "--output-dir", output)
    assert result.returncode == 0, result.stderr
    assert result.stdout.startswith("Modeled pipeline time: ")
    assert f"Open report: {output / 'report.html'}" in result.stdout
    assert {path.name for path in output.iterdir()} == {"report.html"}
    missing = run("verify", "--output-dir", output, "--check-report")
    assert missing.returncode == 2 and "--details" in missing.stderr


@pytest.fixture
def merge_workflow(tmp_path):
    source = tmp_path / "workflow.json"
    source.write_text(json.dumps({"jobs": [
        {"id": "publish", "duration_ms": 40000, "needs": ["required-test"]},
        {"id": "required-test", "duration_ms": 30000, "needs": ["build", "policy"]},
        {"id": "build", "duration_ms": 300000, "needs": ["checkout"], "target": True},
        {"id": "scan", "duration_ms": 900000, "target": True},
        {"id": "policy", "duration_ms": 265000, "needs": ["checkout"]},
        {"id": "checkout", "duration_ms": 10000},
    ]}), encoding="utf-8")
    return source


@pytest.mark.parametrize(("factor", "estimate", "saved", "path"), [
    ("1.25", "1,174.6", "240.9", "checkout > build-linux > integration > publish"),
    ("3", "612.5", "803", "checkout > security-scan > publish"),
])
def test_analyze_speedup_reports_an_arbitrary_factor_for_the_full_workflow(tmp_path, factor, estimate, saved, path):
    result = run(
        "analyze", ROOT / "examples" / "release-workflow.csv", "--speedup", factor,
        "--output-dir", tmp_path / "out",
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[0] == (
        f"At {factor}x speedup: {estimate} s, saving {saved} s. Limited by: {path}"
    )
    assert "Modeled pipeline time: 1,415.5 s." in result.stdout
    assert "Then limited by" not in result.stdout


def test_analyze_accepts_the_exact_switch_ratio_from_details(tmp_path):
    example = ROOT / "examples" / "pytest-bdd"
    args = ("analyze", example / "workflow.json", "--provenance", example / "provenance.json")
    details = run(*args, "--output-dir", tmp_path / "details", "--details")
    assert details.returncode == 0, details.stderr
    ratio = re.search(r"^(\d+/\d+)x +", details.stdout, re.MULTILINE)[1]
    assert ratio == "181/162"

    output = tmp_path / "switch"
    result = run(*args, "--speedup", ratio, "--output-dir", output)
    assert result.returncode == 0, result.stderr
    assert result.stdout.startswith("At 181/162x speedup: 362 s, saving 38 s.")
    report = (output / "report.html").read_text(encoding="utf-8")
    assert '<option value="162/181" selected>' in report
    assert "tie at this point" in report


def test_analyze_finish_at_reports_only_the_gate_and_its_dependencies(tmp_path, merge_workflow):
    result = run("analyze", merge_workflow, "--finish-at", "required-test", "--output-dir", tmp_path / "out")
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[0] == (
        "Modeled time to required-test: 340 s. Limited by: checkout > build > required-test"
    )
    assert "Target jobs: build" in result.stdout
    assert "scan" not in result.stdout and "publish" not in result.stdout


@pytest.mark.parametrize("output_format", ["text", "markdown"])
def test_analyze_combines_speedup_and_finish_at_against_manual_path_sums(tmp_path, merge_workflow, output_format):
    # Exactly two paths reach required-test. Their maxima give the times,
    # independently of the production curve solver.
    fixed_path = 10 + 265 + 30
    baseline = max(10 + 300 + 30, fixed_path)
    estimate = max(10 + 300 * 4 // 5 + 30, fixed_path)
    result = run(
        "analyze", merge_workflow, "--speedup", "1.25", "--finish-at", "required-test",
        "--format", output_format, "--output-dir", tmp_path / "out",
    )
    assert result.returncode == 0, result.stderr
    labels = ("checkout", "build", "policy", "required-test")
    if output_format == "markdown":
        labels = tuple(f"`{job}`" for job in labels)
    checkout, build, policy, finish = labels
    assert result.stdout.splitlines()[0] == (
        f"At 1.25x speedup: {estimate} s to {finish}, saving {baseline - estimate} s. "
        f"Limited by: {checkout} > {policy} > {finish}"
    )
    assert f"Modeled time to {finish}: {baseline} s. Limited by: {checkout} > {build} > {finish}" in result.stdout
    assert "scan" not in result.stdout and "publish" not in result.stdout


@pytest.mark.parametrize(("factor", "retained", "slider", "setting", "duration", "saved", "build_time"), [
    ("1.25", "4/5", "800", "80% remaining · 1.25× speedup", "647 s", "108 s", "432 s"),
    ("1.5", "2/3", "667", "≈ 66.67% remaining · 1.5× speedup · exact 2/3", "575 s", "180 s", "360 s"),
])
def test_analyze_report_starts_at_the_exact_requested_speedup(
    tmp_path, factor, retained, slider, setting, duration, saved, build_time,
):
    source = tmp_path / "registry-release.csv"
    source.write_text(
        "id,duration_s,needs,target\n"
        "checkout,15,,false\n"
        "container-build,540,checkout,true\n"
        "unit-tests,165,container-build,false\n"
        "image-policy,480,checkout,false\n"
        "sign-image,35,unit-tests;image-policy,false\n"
        "nightly-browser,1020,checkout,false\n",
        encoding="utf-8",
    )
    output = tmp_path / "sign-off"
    result = run("analyze", source, "--speedup", factor, "--finish-at", "sign-image", "--output-dir", output)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[0] == (
        f"At {factor}x speedup: {duration} to sign-image, saving {saved}. "
        "Limited by: checkout > container-build > unit-tests > sign-image"
    )

    report = (output / "report.html").read_text(encoding="utf-8")
    assert f'id="current">{duration}</strong>' in report
    assert f'id="savings">{saved} saved against baseline</span>' in report
    assert f'id="fraction" for="factor">{setting}</output>' in report
    assert f'id="factor" type="range" min="0" max="1000" value="{slider}"' in report
    assert 'data-point="1/2" aria-pressed="false"' in report
    primary = re.search(r'<ol class="path" id="path">(.*?)</ol>', report, re.DOTALL)[1]
    assert re.findall(r'<li><span>([^<]+)', primary) == ["checkout", "container-build", "unit-tests", "sign-image"]
    assert f"<strong>{build_time}</strong>" in primary
    payload = json.loads(re.search(r'<script id="gatecurve-data" type="application/json">(.*?)</script>', report)[1])
    assert payload["initial_selection"] == retained


@pytest.mark.parametrize("factor", ["0", "0.999", "nan", "inf", "1.25x"])
def test_analyze_rejects_invalid_speedup(tmp_path, merge_workflow, factor):
    output = tmp_path / "out"
    result = run("analyze", merge_workflow, "--speedup", factor, "--output-dir", output)
    assert result.returncode == 2
    assert "--speedup" in result.stderr and "decimal" in result.stderr
    assert not output.exists()


def test_analyze_rejects_unknown_finish_job(tmp_path, merge_workflow):
    output = tmp_path / "out"
    result = run("analyze", merge_workflow, "--finish-at", "typo", "--output-dir", output)
    assert result.returncode == 2
    assert str(merge_workflow) in result.stderr and "--finish-at" in result.stderr and "typo" in result.stderr
    assert not output.exists()


@pytest.mark.parametrize(("option", "first", "second"), [
    ("--speedup", "1.25", "2"),
    ("--finish-at", "required-test", "publish"),
])
def test_analyze_rejects_repeated_scenario_option(tmp_path, merge_workflow, option, first, second):
    output = tmp_path / "out"
    result = run("analyze", merge_workflow, option, first, f"{option}={second}", "--output-dir", output)
    assert result.returncode == 2
    assert f"argument {option}:" in result.stderr and "only once" in result.stderr
    assert not output.exists()


def test_analyze_saves_a_verifiable_scoped_workflow(tmp_path, merge_workflow):
    output = tmp_path / "out"
    result = run(
        "analyze", merge_workflow, "--finish-at", "required-test", "--speedup", "1", "--details",
        "--output-dir", output,
    )
    assert result.returncode == 0, result.stderr
    scenario = result.stdout.splitlines()[0]
    assert scenario.startswith("At 1x speedup: 340 s to required-test, saving 0 s.")
    assert "Gate time" in result.stdout and "60/53x" in result.stdout
    saved = _current_snapshot(output) / "workflow.json"
    assert {job["id"] for job in json.loads(saved.read_text(encoding="utf-8"))["jobs"]} == {
        "checkout", "build", "policy", "required-test",
    }
    verified = run("verify", "--output-dir", output, "--check-report")
    assert verified.returncode == 0, verified.stderr


def test_demo_is_reproducible_and_verifiable(tmp_path):
    first = tmp_path / "first"
    second = tmp_path / "second"
    result = run("demo", "--output-dir", first, "--details")
    assert result.returncode == 0, result.stderr
    assert "350 s" in result.stdout and "200 s" in result.stdout
    assert run("demo", "--output-dir", second, "--details").returncode == 0
    assert {path.name for path in second.iterdir() if not path.name.startswith(".")} == {"report.html", "current.json"}
    generation = _current_snapshot(second)
    assert _current_snapshot(first).name == generation.name

    certificate = json.loads((generation / "certificate.json").read_text(encoding="utf-8"))
    assert [row["lo"] for row in certificate["segments"]] == ["0", "1/5", "2/5", "7/10"]
    assert [row["targeted_ms"] for row in certificate["segments"]] == [0, 60000, 160000, 300000]
    verification = run("verify", generation / "workflow.json", generation / "certificate.json")
    assert verification.returncode == 0, verification.stderr
    assert "Verified 4 speedup ranges" in verification.stdout

    report = (second / "report.html").read_text(encoding="utf-8")
    assert "228 s" in report
    assert "checkout" in report and "unit-tests" in report
    assert 'id="factor"' in report
    assert "<script src=" not in report and '<link rel="stylesheet"' not in report


def test_zero_duration_target_on_the_limiting_path(tmp_path):
    source = tmp_path / "workflow.json"
    source.write_text('{"jobs":[{"id":"cache-hit","duration_ms":0,"target":true}]}')
    output = tmp_path / "out"
    result = run("analyze", source, "--output-dir", output, "--details")
    assert result.returncode == 0, result.stderr
    assert "Limited by: cache-hit" in result.stdout
    assert "The pipeline stays at 0 s at every speedup." in result.stdout
    assert run("verify", "--output-dir", output, "--check-report").returncode == 0


@pytest.mark.parametrize("output_format", ["text", "markdown"])
def test_analyze_describes_the_floor_at_a_rounded_switch_in_plain_language(tmp_path, output_format):
    source = tmp_path / "near.csv"
    source.write_text(
        "id,duration_s,needs,target\n"
        "build-image,2000,,true\n"
        "integration,1971,,false\n",
        encoding="utf-8",
    )
    result = run("analyze", source, "--format", output_format, "--output-dir", tmp_path / "out")
    assert result.returncode == 0, result.stderr
    assert "about 1.01x" in result.stdout
    assert "Beyond the last switch, the pipeline stays at 1,971 s." in result.stdout
    assert "Use --details for the exact speedup." in result.stdout
    assert "2000/1971" not in result.stdout


def test_text_speedup_keeps_distinct_switches_near_baseline(tmp_path):
    source = tmp_path / "workflow.json"
    source.write_text(json.dumps({"jobs": [
        {"id": "fixed", "duration_ms": 999999999997},
        {"id": "middle-base", "duration_ms": 499999999999},
        {"id": "middle-fast", "duration_ms": 500000000000, "needs": ["middle-base"], "target": True},
        {"id": "fast", "duration_ms": 1000000000000, "target": True},
    ]}))
    result = run("analyze", source, "--output-dir", tmp_path / "out", "--details")
    assert result.returncode == 0, result.stderr
    assert "500000000000/499999999999x" in result.stdout
    assert "250000000000/249999999999x" in result.stdout
    assert result.stdout.count("1.00x") == 0


def test_text_speedup_distinguishes_switches_that_round_to_the_same_value(tmp_path):
    source = tmp_path / "workflow.json"
    source.write_text(json.dumps({"jobs": [
        {"id": "fixed", "duration_ms": 200000000001},
        {"id": "middle-base", "duration_ms": 100000000001},
        {"id": "middle-fast", "duration_ms": 200000000001, "needs": ["middle-base"], "target": True},
        {"id": "fast", "duration_ms": 400000000004, "target": True},
    ]}))
    output = tmp_path / "out"
    summary = run("analyze", source, "--output-dir", output)
    assert summary.returncode == 0, summary.stderr
    assert "Some switches round to the same speedup. Use --details for exact values." in summary.stdout
    assert "200000000003/100000000001x" not in summary.stdout

    result = run("analyze", source, "--output-dir", output, "--details")
    assert result.returncode == 0, result.stderr
    assert "200000000003/100000000001x" in result.stdout
    assert "200000000001/100000000000x" in result.stdout
    assert result.stdout.count("2.00x") == 0


def test_empty_json_jobs_array_explains_what_to_add(tmp_path):
    source = tmp_path / "workflow.json"
    source.write_text('{"jobs":[]}')
    result = run("analyze", source, "--output-dir", tmp_path / "out")
    assert result.returncode == 2
    assert f"{source}: jobs array is empty. Add at least one job with id and duration_ms." in result.stderr


def test_verify_rejects_forged_certificate(tmp_path):
    assert run("demo", "--output-dir", tmp_path, "--details").returncode == 0
    generation = _current_snapshot(tmp_path)
    path = generation / "certificate.json"
    certificate = json.loads(path.read_text(encoding="utf-8"))
    certificate["segments"][0]["fixed_ms"] += 1
    path.write_text(json.dumps(certificate))
    result = run("verify", generation / "workflow.json", path)
    assert result.returncode == 2
    assert "error:" in result.stderr and "Traceback" not in result.stderr


def test_certificate_binds_input_even_when_the_curve_is_unchanged(tmp_path):
    assert run("demo", "--output-dir", tmp_path, "--details").returncode == 0
    generation = _current_snapshot(tmp_path)
    path = generation / "workflow.json"
    workflow = json.loads(path.read_text(encoding="utf-8"))
    workflow["jobs"].append({"id": "unused", "duration_ms": 0})
    path.write_text(json.dumps(workflow))
    result = run("verify", path, generation / "certificate.json")
    assert result.returncode == 2
    assert "workflow digest" in result.stderr


def test_certificate_digest_survives_reordering(tmp_path):
    assert run("demo", "--output-dir", tmp_path, "--details").returncode == 0
    generation = _current_snapshot(tmp_path)
    path = generation / "workflow.json"
    workflow = json.loads(path.read_text(encoding="utf-8"))
    workflow["jobs"].reverse()
    for job in workflow["jobs"]:
        job["needs"].reverse()
    path.write_text(json.dumps(workflow))
    result = run("verify", path, generation / "certificate.json")
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("raw", ['{"jobs": [], "jobs": []}', '{"jobs": "lint"}', '{"jobs":'])
def test_invalid_workflow_leaves_existing_report_untouched(tmp_path, raw):
    path = tmp_path / "bad.json"
    path.write_text(raw)
    report = tmp_path / "report.html"
    report.write_text("previous")
    result = run("analyze", path, "--output-dir", tmp_path)
    assert result.returncode == 2
    assert report.read_text(encoding="utf-8") == "previous"


@pytest.mark.parametrize(("name", "options"), [("report.html", ()), ("current.json", ("--details",))])
def test_output_conflict_does_not_overwrite_input(tmp_path, name, options):
    path = tmp_path / name
    input_text = '{"jobs":[{"id":"test","duration_ms":5}]}'
    path.write_text(input_text)
    result = run("analyze", path, "--output-dir", tmp_path, *options)
    assert result.returncode == 2 and "overwrite an input" in result.stderr
    assert path.read_text(encoding="utf-8") == input_text


def test_report_title_is_escaped(tmp_path):
    workflow = tmp_path / "workflow.json"
    workflow.write_text('{"jobs":[{"id":"test","duration_ms":5}]}')
    title = '<script>alert("x")</script>'
    result = run("analyze", workflow, "--output-dir", tmp_path, "--title", title)
    assert result.returncode == 0, result.stderr
    report = (tmp_path / "report.html").read_text(encoding="utf-8")
    assert title not in report and "&lt;script&gt;alert" in report


def test_archived_actions_example_round_trips(tmp_path):
    workflow = tmp_path / "workflow.json"
    imported = run(
        "import-actions",
        ROOT / "examples" / "actions-plan.json",
        ROOT / "examples" / "actions-jobs.json",
        "--output",
        workflow,
    )
    assert imported.returncode == 0, imported.stderr
    analyzed = run("analyze", workflow, "--output-dir", tmp_path, "--details")
    assert analyzed.returncode == 0, analyzed.stderr
    expected = run("demo", "--output-dir", tmp_path / "demo", "--details")
    assert expected.returncode == 0, expected.stderr
    assert (_current_snapshot(tmp_path) / "certificate.json").read_bytes() == (
        _current_snapshot(tmp_path / "demo") / "certificate.json"
    ).read_bytes()


@pytest.mark.parametrize("failed_file", ["report.html", "current.json"])
def test_failed_publication_preserves_previous_generation(tmp_path, monkeypatch, failed_file):
    from gatecurve import cli

    assert cli.main(["demo", "--output-dir", str(tmp_path), "--details"]) == 0
    filenames = ("current.json", "report.html")
    previous = {name: (tmp_path / name).read_bytes() for name in filenames}
    workflow = tmp_path / "other.json"
    workflow.write_text('{"jobs":[{"id":"test","duration_ms":8,"target":true}]}')

    replace = cli.os.replace
    failed_once = False

    def fail_once(source, destination):
        nonlocal failed_once
        if Path(destination) == tmp_path / failed_file and not failed_once:
            if failed_file == "current.json":
                assert (tmp_path / "report.html").read_bytes() != previous["report.html"]
            failed_once = True
            raise OSError(f"simulated failure publishing {failed_file}")
        return replace(source, destination)

    monkeypatch.setattr(cli.os, "replace", fail_once)
    assert cli.main(["analyze", str(workflow), "--output-dir", str(tmp_path), "--details"]) == 2
    assert failed_once
    assert {name: (tmp_path / name).read_bytes() for name in filenames} == previous


def _read_pointer(path):
    # On Windows a reader can be refused while a writer replaces the pointer file.
    import time

    deadline = time.monotonic() + 30
    while True:
        try:
            return path.read_text(encoding="utf-8")
        except PermissionError:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.02)


def _current_snapshot(output):
    pointer = json.loads(_read_pointer(output / "current.json"))
    assert pointer["schema_version"] == 2
    assert pointer["kind"] in {"analysis", "actions-import"}
    generation = Path(pointer["generation"])
    assert generation.parent == Path(".gatecurve-generations")
    return output / generation


def test_snapshot_reader_pins_a_matching_pair_during_publication(tmp_path, monkeypatch):
    from gatecurve import cli

    output = tmp_path / "output"
    output.mkdir()
    (output / "report.html").write_text("older flat report")
    assert cli.main(["demo", "--output-dir", str(output), "--details"]) == 0
    old = _current_snapshot(output)
    old_files = {path.name: path.read_bytes() for path in old.iterdir()}
    assert sorted(old_files) == ["certificate.json", "report.html", "workflow.json"]

    plan = tmp_path / "updated.json"
    plan.write_text('{"jobs":[{"id":"new-gate","duration_ms":7000}]}')
    analysis = ["analyze", str(plan), "--output-dir", str(output), "--details"]
    replace = cli.os.replace
    observed_between_replacements = False

    def read_while_replacing(source, destination):
        nonlocal observed_between_replacements
        if Path(destination) == output / "report.html":
            observed_between_replacements = True
            assert _current_snapshot(output) == old
            assert {path.name: path.read_bytes() for path in old.iterdir()} == old_files
        return replace(source, destination)

    with monkeypatch.context() as patch:
        patch.setattr(cli.os, "replace", read_while_replacing)
        assert cli.main(analysis) == 0
    assert observed_between_replacements

    new = _current_snapshot(output)
    assert new != old
    assert "new-gate" in (new / "report.html").read_text(encoding="utf-8")
    assert (new / "report.html").read_bytes() == (output / "report.html").read_bytes()
    for generation in (new, old):
        result = run("verify", generation / "workflow.json", generation / "certificate.json")
        assert result.returncode == 0, result.stderr

    assert cli.main(analysis) == 0
    assert _current_snapshot(output) == new
    assert len(list(new.parent.iterdir())) == 2


def test_publish_preserves_an_unrelated_current_json(tmp_path):
    current = tmp_path / "current.json"
    current.write_text('{"project":"other tool"}')
    result = run("demo", "--output-dir", tmp_path, "--details")
    assert result.returncode == 2
    assert current.read_text(encoding="utf-8") == '{"project":"other tool"}'
    assert not (tmp_path / "report.html").exists()


def test_interrupt_after_pointer_swap_keeps_the_committed_snapshot(tmp_path, monkeypatch):
    from gatecurve import cli

    output = tmp_path / "output"
    assert cli.main(["demo", "--output-dir", str(output), "--details"]) == 0
    old = _current_snapshot(output)
    plan = tmp_path / "updated.json"
    plan.write_text('{"jobs":[{"id":"new-gate","duration_ms":7000}]}')
    replace = cli.os.replace

    def interrupt_after_swap(source, destination):
        replace(source, destination)
        if Path(destination) == output / "current.json":
            raise KeyboardInterrupt

    monkeypatch.setattr(cli.os, "replace", interrupt_after_swap)
    with pytest.raises(KeyboardInterrupt):
        cli.main(["analyze", str(plan), "--output-dir", str(output), "--details"])
    new = _current_snapshot(output)
    assert new != old
    assert (output / "report.html").read_bytes() == (new / "report.html").read_bytes()


def test_verify_output_directory_uses_the_current_generation(tmp_path):
    output = tmp_path / "output"
    assert run("demo", "--output-dir", output, "--details").returncode == 0
    previous = _current_snapshot(output)
    plan = tmp_path / "updated.json"
    plan.write_text('{"jobs":[{"id":"new-gate","duration_ms":7000}]}')

    result = run("analyze", plan, "--output-dir", output)
    assert result.returncode == 0, result.stderr
    assert _current_snapshot(output) == previous
    stale = run("verify", "--output-dir", output, "--check-report")
    assert stale.returncode == 2 and "differs from the last report saved with --details" in stale.stderr
    assert str(output / "report.html") in stale.stderr

    result = run("analyze", plan, "--output-dir", output, "--details")
    assert result.returncode == 0, result.stderr
    current = _current_snapshot(output)
    assert str(current / "workflow.json") in result.stdout
    assert str(current / "certificate.json") in result.stdout
    pinned = run("verify", "--output-dir", output, "--check-report")
    assert pinned.returncode == 0, pinned.stderr
    assert "Verified 1 speedup range for the declared workflow." in pinned.stdout
    mixed = run("verify", plan, "--output-dir", output)
    assert mixed.returncode == 2 and "choose" in mixed.stderr.lower()


def test_draft_actions_plan_through_cli(tmp_path):
    capture = ROOT / "examples" / "real-actions" / "capture.json"
    output = tmp_path / "draft.json"
    drafted = run("draft-actions-plan", capture, "--output", output)
    assert drafted.returncode == 0, drafted.stderr
    result = json.loads(output.read_text(encoding="utf-8"))
    archived = json.loads(capture.read_text(encoding="utf-8"))
    names = {job["name"]: job["id"] for page in archived["pages"] for job in page["jobs"]}
    assert len(result["jobs"]) == len(names) == 28
    assert all(
        job["id"] == f'job-{names[job["name"]]}' and job["needs"] == [] and not job["target"]
        for job in result["jobs"]
    )
    assert result["reviewed"] is False
    rejected = run("import-actions", output, capture, "--output", tmp_path / "workflow.json")
    assert rejected.returncode == 2 and "reviewed" in rejected.stderr
    result["reviewed"] = True
    output.write_text(json.dumps(result))
    assert run("import-actions", output, capture, "--output", tmp_path / "workflow.json").returncode == 0


def test_optional_actions_sidecar_binds_observed_report_to_workflow(tmp_path):
    example = ROOT / "examples" / "real-actions"
    capture, plan = example / "capture.json", tmp_path / "plan.json"
    drafted = run("draft-actions-plan", capture, "--workflow", example / "upstream" / "test.yml", "--output", plan)
    assert drafted.returncode == 0, drafted.stderr
    reviewed = json.loads(plan.read_text(encoding="utf-8"))
    reviewed["reviewed"] = True
    for job in reviewed["jobs"]:
        job["target"] = job["name"] == "test (3.11, windows-11-arm)"
    plan.write_text(json.dumps(reviewed), encoding="utf-8")

    workflow = tmp_path / "workflow.json"
    provenance = tmp_path / "provenance.json"
    imported = run(
        "import-actions",
        plan,
        capture,
        "--output", workflow,
        "--provenance-output", provenance,
    )
    assert imported.returncode == 0, imported.stderr
    metadata = json.loads(provenance.read_text(encoding="utf-8"))
    assert metadata["schema_version"] == 1
    assert metadata["run_id"] == 46072515738
    assert metadata["run_attempt"] == 1
    assert metadata["observed_span_ms"] == 295000

    output = tmp_path / "output"
    args = ["analyze", workflow, "--provenance", provenance, "--output-dir", output]
    rendered = run(*args)
    assert rendered.returncode == 0, rendered.stderr
    markdown = run(*args, "--format", "markdown")
    assert markdown.returncode == 0, markdown.stderr
    for result in (rendered, markdown):
        assert "Modeled pipeline time: 291 s." in result.stdout
        assert "Observed job span: 295 s (first job start to last job finish)." in result.stdout
        assert "test (3.11, windows-11-arm)" in result.stdout
        assert "test (3.11, windows-latest)" in result.stdout
        assert "job-140752554197" not in result.stdout
    report = (output / "report.html").read_text(encoding="utf-8")
    assert all(value in report for value in ("295 s", "291 s", "46072515738"))

    gate = next(job_id for job_id, label in metadata["job_labels"].items() if label == "test (3.11, windows-11-arm)")
    scoped_output = tmp_path / "scoped"
    scoped = run(
        "analyze", workflow, "--provenance", provenance, "--output-dir", scoped_output,
        "--finish-at", gate, "--speedup", "1.25", "--format", "markdown",
    )
    assert scoped.returncode == 0, scoped.stderr
    assert "`test (3.11, windows-11-arm)`" in scoped.stdout.splitlines()[0]
    assert "Observed job span" not in scoped.stdout
    scoped_report = (scoped_output / "report.html").read_text(encoding="utf-8")
    assert "test (3.11, windows-11-arm)" in scoped_report
    assert "Observed job span <b>" not in scoped_report

    metadata["workflow_sha256"] = "0" * 64
    provenance.write_text(json.dumps(metadata))
    rejected = run(*args)
    assert rejected.returncode == 2 and "provenance workflow digest" in rejected.stderr
    assert (output / "report.html").read_text(encoding="utf-8") == report


def test_concurrent_writers_publish_a_verifiable_snapshot(tmp_path):
    import time

    output = tmp_path / "output"
    assert run("demo", "--output-dir", output, "--details").returncode == 0
    previous = _current_snapshot(output)
    barrier = tmp_path / "continue"
    worker = """
from contextlib import contextmanager
import os
from pathlib import Path
import sys
import time

from gatecurve import cli, publication

output, plan, signal, barrier = map(Path, sys.argv[1:5])
role = sys.argv[5]
if role == "first":
    replace = os.replace

    def pause(source, destination):
        if Path(destination) == output / "report.html":
            signal.touch()
            end = time.monotonic() + 90
            while not barrier.exists():
                if time.monotonic() >= end:
                    raise OSError("timed out waiting to publish")
                time.sleep(0.01)
        return replace(source, destination)

    os.replace = pause
else:
    lock = publication._writer_lock

    @contextmanager
    def announce(directory):
        signal.touch()
        with lock(directory):
            yield

    publication._writer_lock = announce

raise SystemExit(cli.main(["analyze", str(plan), "--output-dir", str(output), "--details"]))
"""

    def launch(role):
        plan = tmp_path / f"{role}.json"
        plan.write_text(json.dumps({"jobs": [{"id": role, "duration_ms": 1}]}))
        signal = tmp_path / f"{role}.ready"
        process = subprocess.Popen(
            [sys.executable, "-c", worker, str(output), str(plan), str(signal), str(barrier), role],
            cwd=ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            encoding="utf-8",
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        )
        return process, signal

    def await_signal(process, signal):
        deadline = time.monotonic() + 60
        while not signal.is_file():
            assert process.poll() is None, process.communicate()
            assert time.monotonic() < deadline, f"writer did not signal {signal.name}"
            time.sleep(0.01)

    writers = []
    try:
        first, first_signal = launch("first")
        writers.append(first)
        await_signal(first, first_signal)
        second, second_signal = launch("second")
        writers.append(second)
        await_signal(second, second_signal)
        assert _current_snapshot(output) == previous
        assert run("verify", "--output-dir", output).returncode == 0
        barrier.touch()
        for process in writers:
            stdout, stderr = process.communicate(timeout=120)
            assert process.returncode == 0, (stdout, stderr)
    finally:
        barrier.touch()
        for process in writers:
            if process.poll() is None:
                process.kill()
            process.communicate(timeout=60)

    assert run("verify", "--output-dir", output).returncode == 0
    latest = _current_snapshot(output)
    assert "second" in (latest / "report.html").read_text(encoding="utf-8")
    assert run("verify", previous / "workflow.json", previous / "certificate.json").returncode == 0


def test_actions_import_restores_both_explicit_outputs_on_a_failed_replacement(tmp_path, monkeypatch):
    from gatecurve import cli

    example = ROOT / "examples" / "real-actions"
    workflow = tmp_path / "workflow.json"
    sidecar = tmp_path / "metadata" / "provenance.json"
    sidecar.parent.mkdir()
    sidecar.write_bytes(b"previous sidecar")
    workflow.write_bytes(b"previous workflow")
    replace = cli.os.replace
    failed = False

    def fail_workflow(source, destination):
        nonlocal failed
        if Path(destination) == workflow and not failed:
            failed = True
            raise OSError("simulated workflow replacement failure")
        return replace(source, destination)

    monkeypatch.setattr(cli.os, "replace", fail_workflow)
    assert cli.main([
        "import-actions", str(example / "plan.json"), str(example / "capture.json"),
        "--output", str(workflow), "--provenance-output", str(sidecar),
    ]) == 2
    assert failed
    assert (workflow.read_bytes(), sidecar.read_bytes()) == (b"previous workflow", b"previous sidecar")


def test_import_snapshot_keeps_workflow_and_sidecar_paired(tmp_path):
    example = ROOT / "examples" / "real-actions"
    output = tmp_path / "import"
    imported = run("import-actions", example / "plan.json", example / "capture.json", "--output-dir", output)
    assert imported.returncode == 0, imported.stderr
    pair = _current_snapshot(output)
    assert {path.name for path in pair.iterdir()} == {"workflow.json", "provenance.json"}
    assert all(str(pair / name) in imported.stdout for name in ("workflow.json", "provenance.json"))
    assert not (output / "workflow.json").exists()
    analyzed = run(
        "analyze", pair / "workflow.json", "--provenance", pair / "provenance.json",
        "--output-dir", tmp_path / "report",
    )
    assert analyzed.returncode == 0, analyzed.stderr


@pytest.mark.parametrize("first_kind", ["analysis", "actions-import"])
@pytest.mark.parametrize("legacy_pointer", [False, True])
def test_publication_rejects_mixing_snapshot_kinds(tmp_path, first_kind, legacy_pointer):
    source = ROOT / "examples" / "real-actions"
    output = tmp_path / "output"
    commands = {
        "analysis": ["demo", "--output-dir", output, "--details"],
        "actions-import": ["import-actions", source / "plan.json", source / "capture.json", "--output-dir", output],
    }
    published = run(*commands[first_kind])
    assert published.returncode == 0, published.stderr
    current = output / "current.json"
    pointer = json.loads(current.read_bytes())
    generation = output / pointer["generation"]
    if legacy_pointer:
        current.write_text(json.dumps({"schema_version": 1, "generation": pointer["generation"]}))

    previous = {path.relative_to(output): path.read_bytes() for path in output.rglob("*") if path.is_file()}
    other_kind = next(kind for kind in commands if kind != first_kind)
    rejected = run(*commands[other_kind])
    assert rejected.returncode == 2 and "separate --output-dir" in rejected.stderr
    assert first_kind in rejected.stderr and other_kind in rejected.stderr
    assert {path.relative_to(output): path.read_bytes() for path in output.rglob("*") if path.is_file()} == previous

    verification = run("verify", "--output-dir", output)
    if first_kind == "analysis":
        assert verification.returncode == 0, verification.stderr
    else:
        assert verification.returncode == 2 and "actions-import snapshot" in verification.stderr
        assert "analyze" in verification.stderr

    republished = run(*commands[first_kind])
    assert republished.returncode == 0, republished.stderr
    assert json.loads(current.read_bytes()) == {
        "schema_version": 2, "kind": first_kind, "generation": pointer["generation"],
    }
    assert list(generation.parent.iterdir()) == [generation]


def test_concurrent_first_publications_establish_one_snapshot_kind(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    source = ROOT / "examples" / "real-actions"
    output = tmp_path / "output"
    with ThreadPoolExecutor(max_workers=2) as executor:
        analysis = executor.submit(run, "demo", "--output-dir", output, "--details")
        imported = executor.submit(
            run, "import-actions", source / "plan.json", source / "capture.json", "--output-dir", output,
        )
        results = {"analysis": analysis.result(timeout=120), "actions-import": imported.result(timeout=120)}

    assert sorted(result.returncode for result in results.values()) == [0, 2]
    pointer = json.loads((output / "current.json").read_bytes())
    assert results[pointer["kind"]].returncode == 0
    assert _current_snapshot(output).exists()
    assert len(list((output / ".gatecurve-generations").iterdir())) == 1
    rejected = next(result for result in results.values() if result.returncode != 0)
    assert "separate --output-dir" in rejected.stderr


def test_actions_report_rejects_observed_span_below_the_model(tmp_path):
    example = ROOT / "examples" / "real-actions"
    workflow, sidecar = tmp_path / "workflow.json", tmp_path / "provenance.json"
    result = run(
        "import-actions", example / "plan.json", example / "capture.json",
        "--output", workflow, "--provenance-output", sidecar,
    )
    assert result.returncode == 0, result.stderr
    metadata = json.loads(sidecar.read_text(encoding="utf-8"))
    metadata["observed_span_ms"] = 0
    sidecar.write_text(json.dumps(metadata))
    output = tmp_path / "report"
    rejected = run("analyze", workflow, "--provenance", sidecar, "--output-dir", output)
    assert rejected.returncode == 2 and "observed span" in rejected.stderr and "modeled baseline" in rejected.stderr
    assert not output.exists()


def test_concurrent_imports_leave_matching_snapshot_pairs(tmp_path):
    import time

    from gatecurve.formats import parse_actions_provenance, parse_workflow

    source = ROOT / "examples" / "real-actions"
    capture = source / "capture.json"
    output = tmp_path / "import"
    assert run("import-actions", source / "plan.json", capture, "--output-dir", output).returncode == 0
    original = _current_snapshot(output)
    plan = json.loads((source / "plan.json").read_text(encoding="utf-8"))

    def check_pair(directory):
        workflow = parse_workflow(json.loads((directory / "workflow.json").read_text(encoding="utf-8")))
        sidecar = json.loads((directory / "provenance.json").read_text(encoding="utf-8"))
        assert parse_actions_provenance(workflow, sidecar)["observed_span_ms"] == 295000

    writers = []
    seen = {original}
    try:
        for index in range(2):
            job = plan["jobs"][index]
            job["target"] = not job.get("target", False)
            path = tmp_path / f"plan-{index}.json"
            path.write_text(json.dumps(plan))
            writers.append(subprocess.Popen(
                [sys.executable, "-m", "gatecurve", "import-actions", str(path), str(capture),
                 "--output-dir", str(output)],
                cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8",
                env={**os.environ, "PYTHONIOENCODING": "utf-8"},
            ))
        deadline = time.monotonic() + 90
        while any(writer.poll() is None for writer in writers):
            current = _current_snapshot(output)
            if current not in seen:
                check_pair(current)
                seen.add(current)
            assert time.monotonic() < deadline
            time.sleep(0.005)
        for writer in writers:
            assert writer.returncode == 0, writer.communicate()
    finally:
        for writer in writers:
            if writer.poll() is None:
                writer.kill()
            writer.communicate(timeout=60)

    generations = sorted(original.parent.iterdir())
    assert len(generations) == 3
    assert _current_snapshot(output) in generations
    for generation in generations:
        check_pair(generation)


def test_drafting_twice_preserves_the_reviewed_plan(tmp_path):
    jobs = ROOT / "examples" / "real-actions" / "capture.json"
    output = tmp_path / "plan.json"
    assert run("draft-actions-plan", jobs, "--output", output).returncode == 0
    plan = json.loads(output.read_bytes())
    plan["reviewed"] = True
    plan["jobs"][0]["target"] = True
    output.write_text(json.dumps(plan))
    saved = output.read_bytes()
    rejected = run("draft-actions-plan", jobs, "--output", output)
    assert rejected.returncode == 2 and "--force" in rejected.stderr
    assert output.read_bytes() == saved
    assert run("draft-actions-plan", jobs, "--output", output, "--force").returncode == 0
    assert json.loads(output.read_bytes())["reviewed"] is False


def test_report_check_detects_modified_snapshot_html(tmp_path):
    output = tmp_path / "demo"
    assert run("demo", "--output-dir", output, "--details").returncode == 0
    checked = run("verify", "--output-dir", output, "--check-report")
    assert checked.returncode == 0 and f"Verified the report at {output / 'report.html'}." in checked.stdout
    report = _current_snapshot(output) / "report.html"
    report.write_bytes(report.read_bytes() + b"<!-- changed -->")
    assert run("verify", "--output-dir", output).returncode == 0
    changed = run("verify", "--output-dir", output, "--check-report")
    assert changed.returncode == 2 and "generation digest" in changed.stderr


def test_draft_reads_literal_workflow_for_archived_dependencies(tmp_path):
    archived = json.loads((ROOT / "examples" / "actions-jobs.json").read_bytes())["jobs"][:2]
    jobs = tmp_path / "capture.json"
    jobs.write_text(json.dumps({"total_count": 2, "jobs": archived}))
    lint, tests = [row["name"] for row in archived]
    # Names are referenced verbatim so the hints do not depend on job IDs.
    workflow = tmp_path / "workflow.yml"
    workflow.write_text(f"jobs:\n  a:\n    name: {json.dumps(lint)}\n  b:\n    name: {json.dumps(tests)}\n    needs: a\n")
    output = tmp_path / "plan.json"
    result = run("draft-actions-plan", jobs, "--workflow", workflow, "--output", output)
    assert result.returncode == 0, result.stderr
    rows = {row["name"]: row for row in json.loads(output.read_bytes())["jobs"]}
    assert rows[tests]["needs"] == [rows[lint]["id"]]
