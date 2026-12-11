"""Render the verified calculation as a standalone interactive HTML report."""

import html
import json
from fractions import Fraction
from importlib.resources import files
from string import Template

from .core import Segment, Workflow

COLORS = ("#1f5fa8", "#c9781e", "#2e7d5b", "#a0398f", "#6b6b6b", "#b3261e")
INLINE_PATH_LIMIT = 32


def format_seconds(milliseconds) -> str:
    rounded = round(milliseconds)
    seconds, remainder = divmod(rounded, 1000)
    if remainder == 0:
        return f"{seconds:,} s"
    return f"{seconds:,}.{remainder:03d}".rstrip("0") + " s"


def _format_duration(milliseconds) -> str:
    milliseconds = Fraction(milliseconds)
    if milliseconds.denominator == 1:
        return format_seconds(milliseconds)
    exact = f"{milliseconds.numerator:,}/{milliseconds.denominator:,} ms"
    if milliseconds < 1:
        return exact
    return f"≈ {format_seconds(milliseconds)} ({exact})"


def _shared_prefix(paths):
    shared = []
    for job_ids in zip(*paths):
        if any(job_id != job_ids[0] for job_id in job_ids):
            break
        shared.append(job_ids[0])
    return shared


def _path_summary(path) -> str:
    return f"{len(path):,} jobs from {path[0]} to {path[-1]}"


def _job_count(path) -> str:
    return f"{len(path):,} job" + ("s" if len(path) != 1 else "")


def _target_inventory(names: list[str]) -> str:
    if not names:
        return ""
    if len(names) == 1:
        return f'<p id="targeted-jobs" class="path-summary">Target job · {html.escape(names[0])}</p>'
    items = "".join(f"<li>{html.escape(name)}</li>" for name in names)
    return (
        '<details id="targeted-jobs" class="path-summary">'
        f"<summary>Show targeted jobs</summary><ul>{items}</ul></details>"
    )


def _initial_path_rows(path, jobs, labels, selected) -> str:
    if len(path) > INLINE_PATH_LIMIT:
        return ""
    rows = []
    for job_id in path:
        job = jobs[job_id]
        duration = job.duration_ms * selected if job.target else job.duration_ms
        duration += job.queue_ms
        label = labels.get(job_id)
        name = html.escape(label or job_id)
        key = f'<small class="job-key">ID: {html.escape(job_id)}</small>' if label else ""
        tag = '<small>Targeted</small>' if job.target else ""
        rows.append(f"<li><span>{name}{key}{tag}</span><strong>{_format_duration(duration)}</strong></li>")
    return "\n".join(rows)


def _table_path(path, labels) -> str:
    if len(path) > INLINE_PATH_LIMIT:
        return html.escape(_path_summary(path))
    names = []
    for job_id in path:
        label = labels.get(job_id)
        escaped_id = html.escape(job_id)
        names.append(f'{html.escape(label)} <span class="job-key">({escaped_id})</span>' if label else escaped_id)
    return " &rarr; ".join(names)


def _switch_label(point: Fraction) -> str:
    return f"{point} remaining · {1 / point}× speedup"


def _selection_label(point: Fraction, speedup: str, slider_value: int) -> str:
    percent = point * 100
    hundredths = int(percent * 100 + Fraction(1, 2))
    whole, decimal = divmod(hundredths, 100)
    shown = f"{whole}.{decimal:02d}".rstrip("0").rstrip(".")
    prefix = "" if hundredths == percent * 100 else "≈ "
    setting = f"{prefix}{shown}% remaining · {speedup}× speedup"
    if point != Fraction(slider_value, 1000):
        setting += f" · exact {point}"
    return setting


def _floor_setting(segment: Segment) -> tuple[str, str]:
    if segment.targeted_ms:
        return "Reached only when the selected jobs take zero time.", ""
    if segment.hi == 1:
        return "Speeding up the selected jobs saves no time.", ""
    speedup = 1 / segment.hi
    scaled = speedup * 100
    whole, decimal = divmod(round(scaled), 100)
    shown = f"{whole:,}.{decimal:02d}".rstrip("0").rstrip(".")
    if scaled.denominator == 1:
        return f"No further savings beyond {shown}× speedup.", ""
    return (
        f"No further savings beyond about {shown}× speedup.",
        f"<p>Savings stop at an exact speedup of {speedup}×.</p>",
    )


def _switch_picker(points: list[Fraction], selected: Fraction) -> str:
    if not points:
        return ""
    placeholder = "" if selected in points else " selected"
    options = [f'<option value="" disabled{placeholder}>Choose a switch</option>']
    for point in points:
        state = " selected" if point == selected else ""
        options.append(f'<option value="{point}"{state}>{_switch_label(point)}</option>')
    return (
        '<div class="switch-control"><label for="switch-point">Exact switch</label>'
        '<select id="switch-point">' + "".join(options) + "</select></div>"
    )


def make_html(workflow: Workflow, segments: tuple[Segment, ...], title: str, provenance=None, *, speedup=None) -> str:
    assets = files("gatecurve").joinpath("assets")
    chart_segments = list(reversed(segments))
    selected = Fraction(1, 2) if speedup is None else 1 / Fraction(speedup)
    slider_value = int(1000 * selected + Fraction(1, 2))
    active_index = next(index for index, segment in enumerate(chart_segments) if segment.lo <= selected <= segment.hi)
    active = chart_segments[active_index]
    tied = chart_segments[active_index + 1] if active.lo == selected else None
    baseline = segments[-1].fixed_ms + segments[-1].targeted_ms
    current = active.fixed_ms + selected * active.targeted_ms
    jobs = {job.id: job for job in workflow.jobs}
    baseline_inputs = "Original job durations"
    if any(job.queue_ms for job in workflow.jobs):
        baseline_inputs += " and recorded waits"
    job_labels = {
        job_id: label for job_id, label in (provenance or {}).get("job_labels", {}).items()
        if label != job_id
    }
    target_names = [job_labels.get(job.id, job.id) for job in workflow.jobs if job.target]
    path_prefix = _shared_prefix([segment.path for segment in chart_segments])
    long_active = len(active.path) > INLINE_PATH_LIMIT
    long_tied = tied is not None and len(tied.path) > INLINE_PATH_LIMIT

    table_rows = []
    data_segments = []
    for index, segment in enumerate(chart_segments):
        regime = index + 1
        color = COLORS[index % len(COLORS)]
        data_segments.append(
            dict(
                lo=str(segment.lo),
                hi=str(segment.hi),
                fixed=str(segment.fixed_ms),
                targeted=str(segment.targeted_ms),
                path=segment.path[len(path_prefix):],
                color=color,
                regime=regime,
            )
        )
        job_path = _table_path(segment.path, job_labels)
        current_row = ' aria-current="true"' if segment is active else ""
        table_rows.append(
            f'<tr{current_row}><td><button class="inspect" data-segment="{index}" disabled '
            f'style="--path-color:{color}"><span class="dot" aria-hidden="true"></span>'
            f'<span class="regime">Regime {regime}</span>'
            f'<span>{segment.hi} to {segment.lo}</span>'
            f'<span class="sr-only"> retained duration, inspect interval</span></button></td>'
            f"<td>{segment.fixed_ms:,}</td><td>{segment.targeted_ms:,}</td>"
            f'<td class="table-path">{job_path}</td></tr>'
        )

    job_data = {}
    for job in sorted(workflow.jobs, key=lambda job: job.id):
        entry = {"duration": str(job.duration_ms), "target": job.target}
        if job.queue_ms:
            entry["queue"] = str(job.queue_ms)
        if job.id in job_labels:
            entry["label"] = job_labels[job.id]
        job_data[job.id] = entry

    payload = json.dumps(
        {
            "segments": data_segments,
            "jobs": job_data,
            "path_prefix": path_prefix,
            "inline_path_limit": INLINE_PATH_LIMIT,
            "initial_selection": str(selected),
            "baseline": str(baseline),
            "floor": str(segments[0].fixed_ms),
        },
        ensure_ascii=True,
        separators=(",", ":"),
    ).replace("<", "\\u003c")
    switch_count = len(segments) - 1
    switch_points = [segment.lo for segment in chart_segments[:-1]]
    speedup_text = "2" if speedup is None else str(speedup)
    selected_setting = (
        _switch_label(selected)
        if selected in switch_points
        else _selection_label(selected, speedup_text, slider_value)
    )

    archive_source = observed_span = ""
    if provenance is not None:
        run = provenance["run_id"]
        attempt = provenance["run_attempt"]
        attempt_label = f"Attempt <b>{attempt:d}</b>" if attempt is not None else "Attempt unknown"
        archive_source = f'<p class="archive-source">GitHub Actions run <b>{run:d}</b> · {attempt_label}</p>'
        if "observed_span_ms" in provenance:
            observed = _format_duration(provenance["observed_span_ms"])
            observed_span = (
                f'<span class="observed-span">Observed job span <b>{observed}</b>'
                '<span class="span-definition">From the first job start to the last job finish.</span></span>'
            )

    boundary = ""
    if tied is not None:
        boundary = f"Path switch at {selected}. Regimes {active_index + 1} and {active_index + 2} tie at this point."
    floor_setting, exact_floor_setting = _floor_setting(segments[0])

    return Template(assets.joinpath("report.html").read_text(encoding="utf-8")).substitute(
        title=html.escape(title),
        styles=assets.joinpath("report.css").read_text(encoding="utf-8"),
        script=assets.joinpath("report.js").read_text(encoding="utf-8"),
        payload=payload,
        jobs=len(jobs),
        targets=len(target_names),
        target_inventory=_target_inventory(target_names),
        switches=switch_count,
        baseline=format_seconds(baseline),
        baseline_inputs=baseline_inputs,
        archive_source=archive_source,
        observed_span=observed_span,
        current=_format_duration(current),
        savings=_format_duration(baseline - current),
        floor=format_seconds(segments[0].fixed_ms),
        floor_setting=floor_setting,
        exact_floor_setting=exact_floor_setting,
        path=_initial_path_rows(active.path, jobs, job_labels, selected),
        path_hidden=" hidden" if long_active else "",
        path_summary=html.escape(_path_summary(active.path)) if long_active else "",
        summary_hidden="" if long_active else " hidden",
        active_regime=active_index + 1,
        active_jobs=_job_count(active.path),
        boundary=boundary,
        boundary_hidden="" if boundary else " hidden",
        tied_count=f"Regime {active_index + 2} · {_job_count(tied.path)}" if tied else "",
        tied_path=_initial_path_rows(tied.path, jobs, job_labels, selected) if tied else "",
        tied_path_hidden=" hidden" if not tied or long_tied else "",
        tied_summary=html.escape(_path_summary(tied.path)) if long_tied else "",
        tied_summary_hidden="" if long_tied else " hidden",
        long_path_note_hidden="" if any(len(segment.path) > INLINE_PATH_LIMIT for segment in segments) else " hidden",
        selected_setting=selected_setting,
        slider_value=slider_value,
        baseline_pressed=str(selected == 1).lower(),
        double_pressed=str(selected == Fraction(1, 2)).lower(),
        switch_picker=_switch_picker(switch_points, selected),
        table="\n".join(table_rows),
    )
