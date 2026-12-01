"""Render the verified calculation as a standalone interactive HTML report."""

import html
import json
from fractions import Fraction
from importlib.resources import files
from string import Template

from .core import Segment, Workflow

COLORS = ("#42dcc8", "#ffb16c", "#b9a0fb", "#7daeff", "#eb93bc", "#d2d880")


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


def make_html(workflow: Workflow, segments: tuple[Segment, ...], title: str, provenance=None) -> str:
    assets = files("gatecurve").joinpath("assets")
    chart_segments = list(reversed(segments))
    selected = Fraction(1, 2)
    active_index = next(index for index, segment in enumerate(chart_segments) if segment.lo <= selected <= segment.hi)
    active = chart_segments[active_index]
    baseline = segments[-1].fixed_ms + segments[-1].targeted_ms
    current = active.fixed_ms + selected * active.targeted_ms
    jobs = {job.id: job for job in workflow.jobs}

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
                path=segment.path,
                color=color,
                regime=regime,
            )
        )
        job_path = " &rarr; ".join(html.escape(job) for job in segment.path)
        current_row = ' aria-current="true"' if segment is active else ""
        table_rows.append(
            f'<tr{current_row}><td><button class="inspect" data-segment="{index}" '
            f'style="--path-color:{color}"><span class="dot" aria-hidden="true"></span>'
            f'<span class="regime">Regime {regime}</span>'
            f'<span>{segment.hi} to {segment.lo}</span>'
            f'<span class="sr-only"> retained duration, inspect interval</span></button></td>'
            f"<td>{segment.fixed_ms:,}</td><td>{segment.targeted_ms:,}</td>"
            f'<td class="table-path">{job_path}</td></tr>'
        )

    initial_jobs = []
    for job_id in active.path:
        job = jobs[job_id]
        duration = job.duration_ms * selected if job.target else job.duration_ms
        tag = '<small>Targeted</small>' if job.target else ""
        initial_jobs.append(
            f"<li><span>{html.escape(job.id)} {tag}</span>"
            f"<strong>{_format_duration(duration)}</strong></li>"
        )

    payload = json.dumps(
        {
            "segments": data_segments,
            "jobs": {
                job.id: {"duration": str(job.duration_ms), "target": job.target}
                for job in sorted(workflow.jobs, key=lambda job: job.id)
            },
            "baseline": str(baseline),
            "floor": str(segments[0].fixed_ms),
        },
        ensure_ascii=True,
        separators=(",", ":"),
    ).replace("<", "\\u003c")
    switch_count = len(segments) - 1
    switch_points = {segment.lo for segment in chart_segments[:-1]}
    labels = {
        Fraction(1): "Baseline",
        selected: f"2× · switch {selected}" if selected in switch_points else "2×",
        Fraction(0): "Zero time",
    }
    preset_buttons = []
    for point in sorted(switch_points.union(labels), reverse=True):
        label = labels.get(point, str(point))
        pressed = "true" if point == selected else "false"
        preset_buttons.append(f'<button class="preset" data-point="{point}" aria-pressed="{pressed}">{label}</button>')

    archive_source = observed_span = ""
    if provenance is not None:
        run = provenance["run_id"]
        attempt = provenance["run_attempt"]
        attempt_label = f"Attempt <b>{attempt:d}</b>" if attempt is not None else "Attempt unknown"
        archive_source = f'<p class="archive-source">GitHub Actions run <b>{run:d}</b> · {attempt_label}</p>'
        observed = _format_duration(provenance["observed_span_ms"])
        observed_span = f'<span class="observed-span">Observed job span <b>{observed}</b></span>'

    boundary = ""
    if active_index < switch_count and active.lo == selected:
        boundary = f"Path switch at {selected}. Regimes {active_index + 1} and {active_index + 2} tie at this point."

    return Template(assets.joinpath("report.html").read_text(encoding="utf-8")).substitute(
        title=html.escape(title),
        styles=assets.joinpath("report.css").read_text(encoding="utf-8"),
        script=assets.joinpath("report.js").read_text(encoding="utf-8"),
        payload=payload,
        jobs=len(jobs),
        targets=sum(job.target for job in jobs.values()),
        switches=switch_count,
        baseline=format_seconds(baseline),
        archive_source=archive_source,
        observed_span=observed_span,
        current=_format_duration(current),
        savings=_format_duration(baseline - current),
        floor=format_seconds(segments[0].fixed_ms),
        path="\n".join(initial_jobs),
        active_regime=active_index + 1,
        active_jobs=f"{len(active.path):,} job" + ("s" if len(active.path) != 1 else ""),
        boundary=boundary,
        boundary_hidden="" if boundary else " hidden",
        preset_buttons="".join(preset_buttons),
        table="\n".join(table_rows),
    )
