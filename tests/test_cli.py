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

    certificate = json.loads((second / "certificate.json").read_text())
    assert [row["lo"] for row in certificate["segments"]] == ["0", "1/5", "2/5", "7/10"]
    assert [row["targeted_ms"] for row in certificate["segments"]] == [0, 60000, 160000, 300000]
    verification = run("verify", second / "workflow.json", second / "certificate.json")
    assert verification.returncode == 0, verification.stderr
    assert "Verified 4 segments" in verification.stdout

    report = (second / "report.html").read_text()
    assert "228 s" in report
    assert "checkout" in report and "unit-tests" in report
    assert 'id="factor"' in report
    assert "<script src=" not in report and '<link rel="stylesheet"' not in report


def test_verify_rejects_forged_certificate(tmp_path):
    assert run("demo", "--output-dir", tmp_path).returncode == 0
    path = tmp_path / "certificate.json"
    certificate = json.loads(path.read_text())
    certificate["segments"][0]["fixed_ms"] += 1
    path.write_text(json.dumps(certificate))
    result = run("verify", tmp_path / "workflow.json", path)
    assert result.returncode == 2
    assert "error:" in result.stderr and "Traceback" not in result.stderr


def test_certificate_binds_input_even_when_the_curve_is_unchanged(tmp_path):
    assert run("demo", "--output-dir", tmp_path).returncode == 0
    path = tmp_path / "workflow.json"
    workflow = json.loads(path.read_text())
    workflow["jobs"].append({"id": "unused", "duration_ms": 0})
    path.write_text(json.dumps(workflow))
    result = run("verify", path, tmp_path / "certificate.json")
    assert result.returncode == 2
    assert "workflow digest" in result.stderr


def test_certificate_digest_survives_reordering(tmp_path):
    assert run("demo", "--output-dir", tmp_path).returncode == 0
    path = tmp_path / "workflow.json"
    workflow = json.loads(path.read_text())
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
    assert report.read_text() == "previous"


@pytest.mark.parametrize("name", ["certificate.json", "current.json"])
def test_output_conflict_does_not_overwrite_input(tmp_path, name):
    path = tmp_path / name
    input_text = '{"jobs":[{"id":"test","duration_ms":5}]}'
    path.write_text(input_text)
    result = run("analyze", path, "--output-dir", tmp_path)
    assert result.returncode == 2 and "overwrite an input" in result.stderr
    assert path.read_text() == input_text


def test_report_title_is_escaped(tmp_path):
    workflow = tmp_path / "workflow.json"
    workflow.write_text('{"jobs":[{"id":"test","duration_ms":5}]}')
    title = '<script>alert("x")</script>'
    result = run("analyze", workflow, "--output-dir", tmp_path, "--title", title)
    assert result.returncode == 0, result.stderr
    report = (tmp_path / "report.html").read_text()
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
    pointer = json.loads((output / "current.json").read_text())
    assert pointer["schema_version"] == 1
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
    assert "new-gate" in (new / "report.html").read_text()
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
    assert current.read_text() == '{"project":"other tool"}'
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
