"""Check the distributable offline reports through their documented build command."""

from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from zipfile import ZIP_STORED, ZipFile

import pytest

from gatecurve.formats import parse_actions_provenance, parse_workflow, verify_certificate


ROOT = Path(__file__).resolve().parents[1]


def test_release_archive_is_deterministic_and_contains_two_verified_reports(tmp_path):
    first = tmp_path / "first.zip"
    second = tmp_path / "second.zip"
    for output in (first, second):
        result = subprocess.run(
            [sys.executable, "-m", "scripts.build_release_asset", "--output", str(output)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, result.stderr

    assert first.read_bytes() == second.read_bytes()
    expected = {
        "LICENSE", "README.txt", "black/plan.json", "black/capture.json", "black/replay.json",
        "black/provenance.json",
    }
    for case in ("demo", "black"):
        expected.update(f"{case}/{name}" for name in ("report.html", "workflow.json", "certificate.json"))

    with ZipFile(first) as archive:
        assert archive.namelist() == sorted(expected)
        assert all(entry.compress_type == ZIP_STORED for entry in archive.infolist())
        assert all(entry.date_time == (1980, 1, 1, 0, 0, 0) for entry in archive.infolist())
        assert archive.read("LICENSE") == (ROOT / "LICENSE").read_bytes()
        instructions = archive.read("README.txt").decode("utf-8")
        assert "black/report.html" in instructions and "demo/report.html" in instructions

        for case, count in (("demo", 4), ("black", 2)):
            workflow = parse_workflow(json.loads(archive.read(f"{case}/workflow.json")))
            certificate = json.loads(archive.read(f"{case}/certificate.json"))
            assert len(verify_certificate(workflow, certificate)) == count
            report = archive.read(f"{case}/report.html").decode("utf-8")
            assert "<script src=" not in report
            assert '<link rel="stylesheet"' not in report

        evidence = json.loads(archive.read("black/replay.json"))
        for field, name in (("plan_sha256", "plan.json"), ("capture_sha256", "capture.json")):
            assert evidence[field] == sha256(archive.read(f"black/{name}")).hexdigest()
        workflow = parse_workflow(json.loads(archive.read("black/workflow.json")))
        provenance = parse_actions_provenance(workflow, json.loads(archive.read("black/provenance.json")))
        assert provenance["observed_span_ms"] == 295_000
        black_html = archive.read("black/report.html")
        assert black_html == (ROOT / "examples" / "real-actions" / "report.html").read_bytes()
        black = black_html.decode("utf-8")
        assert "<title>Black CI on Windows ARM" in black
        assert "291 s" in black and "193 s" in black and "90/139" in black


def test_failed_release_asset_replacement_leaves_existing_asset_intact(tmp_path, monkeypatch):
    from scripts import build_release_asset

    target = tmp_path / "offline.zip"
    target.write_bytes(b"previous published copy")

    def fail_replace(source, destination):
        assert Path(destination) == target
        with ZipFile(source) as archive:
            assert "black/report.html" in archive.namelist()
        raise OSError("simulated release replacement failure")

    monkeypatch.setattr(build_release_asset.os, "replace", fail_replace)
    assert build_release_asset.main(["--output", str(target)]) == 2
    assert target.read_bytes() == b"previous published copy"
    assert set(tmp_path.iterdir()) == {target}
