"""Load workflows and encode independently checkable result certificates."""

import hashlib
import json
import re
from fractions import Fraction
from pathlib import Path

from .core import Job, Segment, Workflow, verify

SCHEMA_VERSION = 1
EXACT_FRACTION = re.compile(r"[0-9]{1,18}(?:/[0-9]{1,18})?")


def read_json(path: Path) -> object:
    return parse_json(path.read_text(encoding="utf-8"))


def parse_json(text: str) -> object:
    def unique_keys(pairs):
        output = {}
        for key, value in pairs:
            if key in output:
                raise ValueError(f"duplicate JSON key: {key!r}")
            output[key] = value
        return output

    return json.loads(text, object_pairs_hook=unique_keys)


def json_text(value: object) -> str:
    return json.dumps(value, ensure_ascii=True, indent=2) + "\n"


def parse_workflow(raw: object) -> Workflow:
    if not isinstance(raw, dict) or set(raw) != {"jobs"} or not isinstance(raw["jobs"], list):
        raise ValueError("workflow must be an object with a jobs array")
    if not raw["jobs"]:
        raise ValueError("jobs array is empty. Add at least one job with id and duration_ms.")

    jobs = []
    fields = {"id", "duration_ms", "needs", "target", "queue_ms"}
    for index, item in enumerate(raw["jobs"], start=1):
        if not isinstance(item, dict) or not {"id", "duration_ms"} <= set(item) <= fields:
            raise ValueError(f"job {index}: expected id, duration_ms and optional needs, target and queue_ms")
        needs = item.get("needs", [])
        if not isinstance(needs, list):
            raise ValueError(f"job {index}: needs must be an array")
        jobs.append(Job(
            item["id"], item["duration_ms"], tuple(needs), item.get("target", False),
            queue_ms=item.get("queue_ms", 0),
        ))
    return Workflow(tuple(jobs))


def workflow_data(workflow: Workflow) -> dict:
    return {
        "jobs": [
            {
                "id": job.id,
                "duration_ms": job.duration_ms,
                "needs": sorted(job.needs),
                "target": job.target,
                **({"queue_ms": job.queue_ms} if job.queue_ms else {}),
            }
            for job in sorted(workflow.jobs, key=lambda job: job.id)
        ],
    }


def workflow_digest(workflow: Workflow) -> str:
    payload = json.dumps(workflow_data(workflow), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("ascii")).hexdigest()


def certificate_data(workflow: Workflow, segments: tuple[Segment, ...]) -> dict:
    return {
        "schema_version": SCHEMA_VERSION,
        "workflow_sha256": workflow_digest(workflow),
        "segments": [
            {
                "lo": str(segment.lo),
                "hi": str(segment.hi),
                "fixed_ms": segment.fixed_ms,
                "targeted_ms": segment.targeted_ms,
                "path": list(segment.path),
            }
            for segment in segments
        ],
    }


def _fraction(value: object) -> Fraction:
    if not isinstance(value, str) or EXACT_FRACTION.fullmatch(value) is None:
        raise ValueError("certificate endpoints must be canonical rational strings")
    try:
        fraction = Fraction(value)
    except ZeroDivisionError as exc:
        raise ValueError("certificate endpoint denominator must be nonzero") from exc
    if str(fraction) != value:
        raise ValueError("certificate endpoint is not in lowest terms")
    return fraction


def verify_certificate(workflow: Workflow, raw: object) -> tuple[Segment, ...]:
    fields = {"schema_version", "workflow_sha256", "segments"}
    if not isinstance(raw, dict) or set(raw) != fields:
        raise ValueError("expected a Gatecurve certificate object")
    if type(raw["schema_version"]) is not int or raw["schema_version"] != SCHEMA_VERSION:
        raise ValueError("unsupported certificate schema version")
    if raw["workflow_sha256"] != workflow_digest(workflow):
        raise ValueError("certificate workflow digest does not match the input")
    if not isinstance(raw["segments"], list):
        raise ValueError("certificate segments must be an array")

    segments = []
    segment_fields = {"lo", "hi", "fixed_ms", "targeted_ms", "path"}
    for row in raw["segments"]:
        if not isinstance(row, dict) or set(row) != segment_fields:
            raise ValueError("invalid certificate segment fields")
        path = row["path"]
        if not isinstance(path, list) or not all(isinstance(job, str) for job in path):
            raise ValueError("certificate path must be an array of job ids")
        if type(row["fixed_ms"]) is not int or type(row["targeted_ms"]) is not int:
            raise ValueError("certificate path durations must be integers")
        segments.append(
            Segment(
                _fraction(row["lo"]),
                _fraction(row["hi"]),
                row["fixed_ms"],
                row["targeted_ms"],
                tuple(path),
            )
        )
    result = tuple(segments)
    verify(workflow, result)
    return result



def actions_provenance_data(workflow: Workflow, metadata: dict) -> dict:
    return {"schema_version": 1, "workflow_sha256": workflow_digest(workflow), **metadata}


def parse_actions_provenance(workflow: Workflow, payload: object) -> dict:
    expected = {"schema_version", "workflow_sha256", "run_id", "run_attempt", "observed_span_ms"}
    if not isinstance(payload, dict) or not expected <= set(payload) <= expected | {"job_labels"}:
        raise ValueError("expected a Gatecurve Actions provenance object")
    if type(payload["schema_version"]) is not int or payload["schema_version"] != 1:
        raise ValueError("unsupported Actions provenance schema version")
    if payload["workflow_sha256"] != workflow_digest(workflow):
        raise ValueError("provenance workflow digest does not match the input")

    run_id = payload["run_id"]
    attempt = payload["run_attempt"]
    span = payload["observed_span_ms"]
    if type(run_id) is not int or run_id < 1:
        raise ValueError("provenance run_id must be a positive integer")
    if attempt is not None and (type(attempt) is not int or attempt < 1):
        raise ValueError("provenance run_attempt must be a positive integer or null")
    if type(span) is int:
        valid_span = span >= 0
    else:
        try:
            exact = _fraction(span)
            valid_span = exact.denominator > 1 and exact > 0
        except ValueError:
            valid_span = False
    if not valid_span:
        raise ValueError("provenance observed_span_ms must be nonnegative integer milliseconds or a rational string")

    metadata = {"run_id": run_id, "run_attempt": attempt, "observed_span_ms": span}
    if "job_labels" in payload:
        labels = payload["job_labels"]
        job_ids = {job.id for job in workflow.jobs}
        if not isinstance(labels, dict) or any(
            job_id not in job_ids or not isinstance(label, str) or not label.strip()
            for job_id, label in labels.items()
        ):
            raise ValueError("provenance job_labels must map workflow job IDs to nonempty strings")
        metadata["job_labels"] = labels
    return metadata
