"""Suggest Actions dependencies from a locally parsed workflow."""

from graphlib import CycleError, TopologicalSorter
from itertools import product
from math import isfinite, prod
import re

from .actions import draft_plan


_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_-]*")
_NAME_REFERENCE = re.compile(r"\$\{\{\s*matrix\.([A-Za-z_][A-Za-z0-9_-]*)\s*\}\}")
_POSITIVE_DECIMAL = re.compile(r"[1-9][0-9]*")
_CONSTANT_FROM_JSON = re.compile(r"\$\{\{\s*fromJSON\s*\(\s*'([1-9][0-9]*)'\s*\)\s*\}\}", re.IGNORECASE)
_MAX_MATRIX_CELLS = 256
_MAX_HINT_EDGES = 200_000


def infer_draft_plan(workflow: object, jobs_payload: object) -> tuple[dict, tuple[str, ...]]:
    """Return an unreviewed import plan and any unresolved topology details."""
    plan, warnings, _ = infer_workflow_topology(workflow, jobs_payload)
    return plan, warnings


def infer_workflow_topology(
    workflow: object, jobs_payload: object, *, require_parallel_limits=False, parallel_limit_warnings=None,
):
    """Return an unreviewed plan, topology warnings, and fixed matrix limits.

    Apply hints only after literal workflow job names match the archive one
    to one. Use the observed set of jobs without evaluating job conditions.
    Collect diagnostics for omitted limits in parallel_limit_warnings when supplied.
    """
    plan = draft_plan(jobs_payload)
    if not isinstance(workflow, dict) or not isinstance(workflow.get("jobs"), dict) or not workflow["jobs"]:
        raise ValueError("the workflow must contain a nonempty jobs mapping")
    jobs = workflow["jobs"]

    groups = {}
    owners = {}
    warnings = []
    for group, job in jobs.items():
        try:
            if not _is_identifier(group) or not isinstance(job, dict):
                raise ValueError("expected a literal job ID and a job mapping")
            names = _job_names(group, job)
            for name in names:
                if name in owners:
                    raise ValueError(f"ambiguous display name {name!r}, also produced by {owners[name]!r}")
                owners[name] = group
            groups[group] = names
        except ValueError as exc:
            warnings.append(f"Workflow job {group!r}: {exc}.")
    if warnings:
        return plan, tuple(warnings), ()

    row_by_name = {row["name"]: row for row in plan["jobs"]}
    missing = owners.keys() - row_by_name.keys()
    if missing:
        warnings.append(f"Workflow has {len(missing)} missing archived display names: {_preview(missing)}.")
    unmatched = row_by_name.keys() - owners.keys()
    if unmatched:
        warnings.append(f"Workflow has {len(unmatched)} unmatched archived display names: {_preview(unmatched)}.")
    if warnings:
        return plan, tuple(warnings), ()

    needs_by_group = {}
    for group, job in jobs.items():
        try:
            needs = _literal_needs(job)
            unknown = set(needs) - groups.keys()
            if unknown:
                raise ValueError(f"unknown prerequisite IDs: {_preview(unknown)}")
            needs_by_group[group] = needs
        except ValueError as exc:
            warnings.append(f"Workflow job {group!r}: {exc}.")
    try:
        TopologicalSorter(needs_by_group).prepare()
    except CycleError:
        warnings.append("Literal workflow prerequisites contain a cycle. Dependency hints were omitted.")
        return plan, tuple(warnings), ()

    edge_count = sum(
        len(groups[group]) * sum(len(groups[other]) for other in needs)
        for group, needs in needs_by_group.items()
    )
    if edge_count > _MAX_HINT_EDGES:
        warnings.append(f"Expanded prerequisites exceed {_MAX_HINT_EDGES} edges. Dependency hints were omitted.")
        return plan, tuple(warnings), ()

    archive_order = {row["name"]: index for index, row in enumerate(plan["jobs"])}
    for group, needs in needs_by_group.items():
        parents = sorted((name for other in needs for name in groups[other]), key=archive_order.__getitem__)
        parent_ids = [row_by_name[parent]["id"] for parent in parents]
        for name in groups[group]:
            row_by_name[name]["needs"] = list(parent_ids)

    limits = []
    for group, job in jobs.items():
        strategy = job.get("strategy", {})
        if "matrix" not in strategy or "max-parallel" not in strategy:
            continue
        value = strategy["max-parallel"]
        limit = _matrix_limit(value)
        if limit is not None:
            limits.append((limit, tuple(groups[group])))
        elif require_parallel_limits:
            raise ValueError(
                f"jobs.{group}.strategy.max-parallel needs a fixed positive integer. "
                "Use a value such as 2 or supply the actual slot limits with --max-parallel."
            )
        elif parallel_limit_warnings is not None:
            parallel_limit_warnings.append(
                f"jobs.{group}.strategy.max-parallel: could not read {value!r} as a fixed positive integer. "
                "The draft omits this limit. Supply all slot limits to compare-runs with one "
                "--max-parallel N JOB [JOB ...] per group."
            )
    return plan, tuple(warnings), tuple(limits)


def _matrix_limit(value):
    if type(value) is int and value > 0:
        return value
    if isinstance(value, str):
        text = value.strip()
        match = _CONSTANT_FROM_JSON.fullmatch(text)
        if match:
            text = match[1]
        if _POSITIVE_DECIMAL.fullmatch(text):
            try:
                return int(text)
            except ValueError:
                return None
    return None


def _job_names(group: str, job: dict) -> list[str]:
    if "uses" in job:
        raise ValueError("reusable workflow job names must be mapped manually")
    strategy = job.get("strategy", {})
    if not isinstance(strategy, dict):
        raise ValueError("expected a literal strategy mapping")
    if "matrix" not in strategy:
        return [_display_name(group, job, None)]
    return [_display_name(group, job, row) for row in _matrix_rows(strategy["matrix"])]


def _display_name(group: str, job: dict, row) -> str:
    if "name" not in job:
        if row is None:
            return group
        return f"{group} ({', '.join(_scalar_text(value) for value in row.values())})"
    name = job["name"]
    if not isinstance(name, str) or not name.strip():
        raise ValueError("expected a nonempty literal display name or a simple matrix template")

    def substitute(match):
        key = match[1]
        if row is None or key not in row:
            raise ValueError(f"unknown matrix name value {key!r}")
        return _scalar_text(row[key])

    result = _NAME_REFERENCE.sub(substitute, name)
    if "${{" in result:
        raise ValueError("display name contains unsupported expressions")
    return result


def _matrix_rows(matrix: object) -> list[dict]:
    if not isinstance(matrix, dict):
        raise ValueError("expected a literal matrix mapping")
    axes = {}
    for key, values in matrix.items():
        if key in ("exclude", "include"):
            continue
        if not _is_identifier(key) or not isinstance(values, list) or not values:
            raise ValueError("expected literal matrix axes with nonempty scalar lists")
        if any(not _is_scalar(value) for value in values):
            raise ValueError("expected literal scalar matrix values")
        axes[key] = values
    if prod(map(len, axes.values())) > _MAX_MATRIX_CELLS:
        raise ValueError(f"matrix expands beyond {_MAX_MATRIX_CELLS} cells")

    excludes = _selectors(matrix, "exclude")
    includes = _selectors(matrix, "include")
    if any(set(entry) - axes.keys() for entry in excludes):
        raise ValueError("matrix exclude contains an unknown axis")
    originals = [dict(zip(axes, values)) for values in product(*axes.values())] if axes else []
    originals = [
        row for row in originals
        if not any(all(_same_value(row[key], value) for key, value in entry.items()) for entry in excludes)
    ]
    rows = [row.copy() for row in originals]
    extra_rows = []
    for entry in includes:
        matches = [
            index for index, row in enumerate(originals)
            if all(key not in row or _same_value(row[key], value) for key, value in entry.items())
        ]
        if matches:
            # Later includes can override keys added by earlier includes.
            for index in matches:
                rows[index].update(entry)
        else:
            extra_rows.append(entry)
    rows.extend(extra_rows)
    if not rows or len(rows) > _MAX_MATRIX_CELLS:
        raise ValueError(f"expected a matrix expanding to 1 to {_MAX_MATRIX_CELLS} cells")
    return rows


def _selectors(matrix: dict, key: str) -> list[dict]:
    entries = matrix.get(key, [])
    if not isinstance(entries, list) or len(entries) > _MAX_MATRIX_CELLS:
        raise ValueError(f"expected a literal matrix {key} list with at most {_MAX_MATRIX_CELLS} entries")
    for entry in entries:
        if not isinstance(entry, dict) or not entry or any(
            not _is_identifier(axis) or not _is_scalar(value) for axis, value in entry.items()
        ):
            raise ValueError(f"expected literal scalar matrix {key} entries")
    return entries


def _literal_needs(job: dict) -> list[str]:
    needs = job.get("needs", [])
    if isinstance(needs, str):
        needs = [needs]
    if not isinstance(needs, list) or any(not _is_identifier(need) for need in needs):
        raise ValueError("needs must be a literal job ID or an array of literal job IDs")
    if len(set(needs)) != len(needs):
        raise ValueError("needs contains repeated job IDs")
    return needs


def _is_identifier(value: object) -> bool:
    return isinstance(value, str) and _IDENTIFIER.fullmatch(value) is not None


def _is_scalar(value: object) -> bool:
    if isinstance(value, str):
        return "${{" not in value
    return type(value) in (int, bool) or type(value) is float and isfinite(value)


def _same_value(left: object, right: object) -> bool:
    return type(left) is type(right) and left == right


def _scalar_text(value: object) -> str:
    return str(value).lower() if isinstance(value, bool) else str(value)


def _preview(values: set[str]) -> str:
    return ", ".join(repr(value) for value in sorted(values)[:5])
