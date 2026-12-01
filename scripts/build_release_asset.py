"""Build a reproducible release ZIP with two standalone reports and certificates."""

import argparse
from hashlib import sha256
import os
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile
from zipfile import ZIP_STORED, ZipFile, ZipInfo

from gatecurve.actions import import_actions_with_provenance
from gatecurve.core import Workflow, sweep
from gatecurve.demo import demo_workflow
from gatecurve.formats import (
    actions_provenance_data, certificate_data, json_text, read_json, verify_certificate, workflow_data,
)
from gatecurve.publication import check_destinations
from gatecurve.report import make_html


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT = Path("build/release/gatecurve-offline-reports.zip")
BLACK_SOURCE = ROOT / "examples" / "real-actions"
README = """Gatecurve offline reports

Extract this ZIP and open demo/report.html or black/report.html in a browser.
Both reports contain their controls and data. They work without a network.

The demo is a synthetic release pipeline. The Black replay is based on a
public GitHub Actions attempt with 28 successful jobs.
https://github.com/psf/black/actions/runs/46072515738/attempts/1

Each report includes a normalized workflow and a matching certificate.
Black also includes its capture, reviewed plan, timing sidecar, and the
original Black test workflow with its MIT license under black/upstream/.
The replay manifest records the public source and original input hashes.
With Gatecurve available, verify either pair from the extracted folder.

    python -m gatecurve verify demo/workflow.json demo/certificate.json
    python -m gatecurve verify black/workflow.json black/certificate.json
"""


def _report_files(workflow: Workflow, title: str, provenance=None) -> dict[str, bytes]:
    segments = sweep(workflow)
    certificate = certificate_data(workflow, segments)
    verify_certificate(workflow, certificate)
    return {
        "report.html": make_html(workflow, segments, title, provenance=provenance).encode("utf-8"),
        "workflow.json": json_text(workflow_data(workflow)).encode("utf-8"),
        "certificate.json": json_text(certificate).encode("utf-8"),
    }


def build_release_asset(output: Path) -> None:
    """Generate both report bundles and replace the destination only once ready."""
    license_path = ROOT / "LICENSE"
    plan_path = BLACK_SOURCE / "plan.json"
    jobs_path = BLACK_SOURCE / "capture.json"
    replay_path = BLACK_SOURCE / "replay.json"
    upstream_workflow = BLACK_SOURCE / "upstream" / "test.yml"
    upstream_license = BLACK_SOURCE / "upstream" / "LICENSE"
    inputs = {
        "plan_sha256": plan_path, "capture_sha256": jobs_path, "pinned_workflow_sha256": upstream_workflow,
    }
    check_destinations([output], [license_path, replay_path, upstream_license, *inputs.values()])
    evidence = read_json(replay_path)
    for key, path in inputs.items():
        if not isinstance(evidence, dict) or evidence.get(key) != sha256(path.read_bytes()).hexdigest():
            raise ValueError(f"Black replay evidence does not match {path.name}")

    black, provenance = import_actions_with_provenance(read_json(plan_path), read_json(jobs_path))
    files = {
        "LICENSE": license_path.read_bytes(),
        "README.txt": README.encode("utf-8"),
        "black/replay.json": replay_path.read_bytes(),
        "black/plan.json": plan_path.read_bytes(),
        "black/capture.json": jobs_path.read_bytes(),
        "black/provenance.json": json_text(actions_provenance_data(black, provenance)).encode("utf-8"),
        "black/upstream/test.yml": upstream_workflow.read_bytes(),
        "black/upstream/LICENSE": upstream_license.read_bytes(),
    }
    for folder, workflow, title, timing in (
        ("demo", demo_workflow(), "Release pipeline", None),
        ("black", black, "Black CI on Windows ARM", provenance),
    ):
        for name, data in _report_files(workflow, title, timing).items():
            files[f"{folder}/{name}"] = data

    output.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=output.parent, prefix=".gatecurve-release-", delete=False) as stream:
        temporary = Path(stream.name)
        try:
            with ZipFile(stream, "w") as archive:
                for name in sorted(files):
                    entry = ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
                    entry.create_system = 3  # Unix permissions on every host.
                    entry.external_attr = 0o100644 << 16
                    archive.writestr(entry, files[name], compress_type=ZIP_STORED)
            stream.close()
            os.replace(temporary, output)
        finally:
            temporary.unlink(missing_ok=True)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    arguments = parser.parse_args(argv)
    try:
        build_release_asset(arguments.output)
    except (OSError, ValueError) as exc:
        print(f"build_release_asset: {exc}", file=sys.stderr)
        return 2
    print(f"Wrote {arguments.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
