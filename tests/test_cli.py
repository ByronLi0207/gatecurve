"""Run the supported entry point as a separate process."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def run(*args):
    return subprocess.run(
        [sys.executable, "-m", "gatecurve", *(str(arg) for arg in args)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


def test_demo_is_reproducible_and_verifiable(tmp_path):
    first = tmp_path / "first"
    second = tmp_path / "second"
    result = run("demo", "--output-dir", first)
    assert result.returncode == 0, result.stderr
    assert "350 s" in result.stdout and "200 s" in result.stdout
    assert run("demo", "--output-dir", second).returncode == 0
    filenames = {"workflow.json", "certificate.json", "report.html", "current.json"}
    assert {path.name for path in second.iterdir() if not path.name.startswith(".")} == filenames
    assert all((first / name).read_bytes() == (second / name).read_bytes() for name in filenames)

    certificate = json.loads((second / "certificate.json").read_text(encoding="utf-8"))
    assert [row["lo"] for row in certificate["segments"]] == ["0", "1/5", "2/5", "7/10"]
    assert [row["targeted_ms"] for row in certificate["segments"]] == [0, 60000, 160000, 300000]
    verification = run("verify", second / "workflow.json", second / "certificate.json")
    assert verification.returncode == 0, verification.stderr
    assert "Verified 4 segments" in verification.stdout

    report = (second / "report.html").read_text(encoding="utf-8")
    assert "228 s" in report
    assert "checkout" in report and "unit-tests" in report
    assert 'id="factor"' in report
    assert "<script src=" not in report and '<link rel="stylesheet"' not in report


def test_zero_duration_target_on_the_limiting_path(tmp_path):
    source = tmp_path / "workflow.json"
    source.write_text('{"jobs":[{"id":"cache-hit","duration_ms":0,"target":true}]}')
    output = tmp_path / "out"
    result = run("analyze", source, "--output-dir", output)
    assert result.returncode == 0, result.stderr
    assert "Limited by: cache-hit" in result.stdout
    assert "The pipeline stays at 0 s at every speedup." in result.stdout
    assert run("verify", "--output-dir", output, "--check-report").returncode == 0


def test_text_speedup_keeps_distinct_switches_near_baseline(tmp_path):
    source = tmp_path / "workflow.json"
    source.write_text(json.dumps({"jobs": [
        {"id": "fixed", "duration_ms": 999999999997},
        {"id": "middle-base", "duration_ms": 499999999999},
        {"id": "middle-fast", "duration_ms": 500000000000, "needs": ["middle-base"], "target": True},
        {"id": "fast", "duration_ms": 1000000000000, "target": True},
    ]}))
    result = run("analyze", source, "--output-dir", tmp_path / "out")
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
    result = run("analyze", source, "--output-dir", tmp_path / "out")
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
    assert run("demo", "--output-dir", tmp_path).returncode == 0
    path = tmp_path / "certificate.json"
    certificate = json.loads(path.read_text(encoding="utf-8"))
    certificate["segments"][0]["fixed_ms"] += 1
    path.write_text(json.dumps(certificate))
    result = run("verify", tmp_path / "workflow.json", path)
    assert result.returncode == 2
    assert "error:" in result.stderr and "Traceback" not in result.stderr


def test_certificate_binds_input_even_when_the_curve_is_unchanged(tmp_path):
    assert run("demo", "--output-dir", tmp_path).returncode == 0
    path = tmp_path / "workflow.json"
    workflow = json.loads(path.read_text(encoding="utf-8"))
    workflow["jobs"].append({"id": "unused", "duration_ms": 0})
    path.write_text(json.dumps(workflow))
    result = run("verify", path, tmp_path / "certificate.json")
    assert result.returncode == 2
    assert "workflow digest" in result.stderr


def test_certificate_digest_survives_reordering(tmp_path):
    assert run("demo", "--output-dir", tmp_path).returncode == 0
    path = tmp_path / "workflow.json"
    workflow = json.loads(path.read_text(encoding="utf-8"))
    workflow["jobs"].reverse()
    for job in workflow["jobs"]:
        job["needs"].reverse()
    path.write_text(json.dumps(workflow))
    result = run("verify", path, tmp_path / "certificate.json")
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


@pytest.mark.parametrize("name", ["certificate.json", "current.json"])
def test_output_conflict_does_not_overwrite_input(tmp_path, name):
    path = tmp_path / name
    input_text = '{"jobs":[{"id":"test","duration_ms":5}]}'
    path.write_text(input_text)
    result = run("analyze", path, "--output-dir", tmp_path)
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
    analyzed = run("analyze", workflow, "--output-dir", tmp_path)
    assert analyzed.returncode == 0, analyzed.stderr
    expected = run("demo", "--output-dir", tmp_path / "demo")
    assert expected.returncode == 0, expected.stderr
    assert (tmp_path / "certificate.json").read_bytes() == (
        tmp_path / "demo" / "certificate.json"
    ).read_bytes()


def test_failed_publication_preserves_previous_generation(tmp_path, monkeypatch):
    from gatecurve import cli

    assert cli.main(["demo", "--output-dir", str(tmp_path)]) == 0
    filenames = ("workflow.json", "certificate.json", "report.html")
    previous = {name: (tmp_path / name).read_bytes() for name in filenames}
    workflow = tmp_path / "other.json"
    workflow.write_text('{"jobs":[{"id":"test","duration_ms":8,"target":true}]}')

    replace = cli.os.replace
    failed_once = False

    def fail_report_once(source, destination):
        nonlocal failed_once
        if Path(destination) == tmp_path / "report.html" and not failed_once:
            failed_once = True
            raise OSError("simulated failure publishing the report")
        return replace(source, destination)

    monkeypatch.setattr(cli.os, "replace", fail_report_once)
    assert cli.main(["analyze", str(workflow), "--output-dir", str(tmp_path)]) == 2
    assert failed_once
    assert {name: (tmp_path / name).read_bytes() for name in filenames} == previous


def _current_snapshot(output):
    pointer = json.loads((output / "current.json").read_text(encoding="utf-8"))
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
    assert cli.main(["demo", "--output-dir", str(output)]) == 0
    old = _current_snapshot(output)
    old_files = {path.name: path.read_bytes() for path in old.iterdir()}
    assert sorted(old_files) == ["certificate.json", "report.html", "workflow.json"]

    plan = tmp_path / "updated.json"
    plan.write_text('{"jobs":[{"id":"new-gate","duration_ms":7000}]}')
    analysis = ["analyze", str(plan), "--output-dir", str(output)]
    replace = cli.os.replace
    observed_between_replacements = False

    def read_while_replacing(source, destination):
        nonlocal observed_between_replacements
        if Path(destination) == output / "report.html":
            observed_between_replacements = True
            assert (output / "certificate.json").read_bytes() != old_files["certificate.json"]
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
    assert (new / "certificate.json").read_bytes() == (output / "certificate.json").read_bytes()
    for generation in (new, old):
        result = run("verify", generation / "workflow.json", generation / "certificate.json")
        assert result.returncode == 0, result.stderr

    assert cli.main(analysis) == 0
    assert _current_snapshot(output) == new
    assert len(list(new.parent.iterdir())) == 2


def test_failed_pointer_replacement_preserves_last_publication(tmp_path, monkeypatch):
    from gatecurve import cli

    output = tmp_path / "output"
    assert cli.main(["demo", "--output-dir", str(output)]) == 0
    names = ("current.json", "certificate.json", "report.html", "workflow.json")
    previous = {name: (output / name).read_bytes() for name in names}
    plan = tmp_path / "updated.json"
    plan.write_text('{"jobs":[{"id":"new-gate","duration_ms":7000}]}')

    replace = cli.os.replace

    def fail_pointer(source, destination):
        if Path(destination) == output / "current.json":
            assert (output / "report.html").read_bytes() != previous["report.html"]
            raise OSError("simulated failure publishing the current pointer")
        return replace(source, destination)

    monkeypatch.setattr(cli.os, "replace", fail_pointer)
    assert cli.main(["analyze", str(plan), "--output-dir", str(output)]) == 2
    assert {name: (output / name).read_bytes() for name in names} == previous


def test_publish_preserves_an_unrelated_current_json(tmp_path):
    current = tmp_path / "current.json"
    current.write_text('{"project":"other tool"}')
    result = run("demo", "--output-dir", tmp_path)
    assert result.returncode == 2
    assert current.read_text(encoding="utf-8") == '{"project":"other tool"}'
    assert not (tmp_path / "report.html").exists()


def test_interrupt_after_pointer_swap_keeps_the_committed_snapshot(tmp_path, monkeypatch):
    from gatecurve import cli

    output = tmp_path / "output"
    assert cli.main(["demo", "--output-dir", str(output)]) == 0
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
        cli.main(["analyze", str(plan), "--output-dir", str(output)])
    new = _current_snapshot(output)
    assert new != old
    for name in ("certificate.json", "report.html"):
        assert (output / name).read_bytes() == (new / name).read_bytes()


def test_verify_output_directory_uses_the_current_generation(tmp_path):
    output = tmp_path / "output"
    assert run("demo", "--output-dir", output).returncode == 0
    old_flat_workflow = (output / "workflow.json").read_bytes()
    plan = tmp_path / "updated.json"
    plan.write_text('{"jobs":[{"id":"new-gate","duration_ms":7000}]}')

    result = run("analyze", plan, "--output-dir", output)
    assert result.returncode == 0, result.stderr
    current = _current_snapshot(output)
    assert str(current / "workflow.json") in result.stdout
    assert str(current / "certificate.json") in result.stdout
    assert (output / "workflow.json").read_bytes() == old_flat_workflow
    direct = run("verify", output / "workflow.json", output / "certificate.json")
    assert direct.returncode == 2 and "workflow digest" in direct.stderr

    pinned = run("verify", "--output-dir", output)
    assert pinned.returncode == 0, pinned.stderr
    assert "Verified 1 segment across the full interval" in pinned.stdout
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
    workflow = tmp_path / "workflow.json"
    provenance = tmp_path / "provenance.json"
    imported = run(
        "import-actions",
        example / "plan.json",
        example / "capture.json",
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
    report = (output / "report.html").read_text(encoding="utf-8")
    assert all(value in report for value in ("295 s", "291 s", "46072515738"))

    metadata["workflow_sha256"] = "0" * 64
    provenance.write_text(json.dumps(metadata))
    rejected = run(*args)
    assert rejected.returncode == 2 and "provenance workflow digest" in rejected.stderr
    assert (output / "report.html").read_text(encoding="utf-8") == report


def test_concurrent_writers_publish_a_verifiable_snapshot(tmp_path):
    import time

    output = tmp_path / "output"
    assert run("demo", "--output-dir", output).returncode == 0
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

raise SystemExit(cli.main(["analyze", str(plan), "--output-dir", str(output)]))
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
            text=True,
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
        "analysis": ["demo", "--output-dir", output],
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
        analysis = executor.submit(run, "demo", "--output-dir", output)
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
                cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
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
    assert run("demo", "--output-dir", output).returncode == 0
    checked = run("verify", "--output-dir", output, "--check-report")
    assert checked.returncode == 0 and "generation digest" in checked.stdout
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
