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


def make_html(workflow: Workflow, segments: tuple[Segment, ...], title: str) -> str:
    assets = files("gatecurve").joinpath("assets")
    chart_segments = list(reversed(segments))
    selected = Fraction(1, 2)
    active = next(segment for segment in chart_segments if segment.lo <= selected <= segment.hi)
    baseline = segments[-1].fixed_ms + segments[-1].targeted_ms
    current = active.fixed_ms + selected * active.targeted_ms
    jobs = {job.id: job for job in workflow.jobs}

    table_rows = []
    data_segments = []
    for index, segment in enumerate(chart_segments):
        color = COLORS[index % len(COLORS)]
        data_segments.append(
            dict(
                lo=str(segment.lo),
                hi=str(segment.hi),
                fixed=str(segment.fixed_ms),
                targeted=str(segment.targeted_ms),
                path=segment.path,
                color=color,
            )
        )
        job_path = " &rarr; ".join(html.escape(job) for job in segment.path)
        current_row = ' aria-current="true"' if segment is active else ""
        table_rows.append(
            f'<tr{current_row}><td><button class="inspect" data-segment="{index}" '
            f'style="--path-color:{color}"><span class="dot"></span>'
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
            f"<strong>{format_seconds(duration)}</strong></li>"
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
    switch_buttons = []
    for segment in chart_segments[:-1]:
        point = str(segment.lo)
        switch_buttons.append(
            f'<button class="preset" data-point="{point}" aria-pressed="false">{point}</button>'
        )

    return Template(assets.joinpath("report.html").read_text(encoding="utf-8")).substitute(
        title=html.escape(title),
        styles=assets.joinpath("report.css").read_text(encoding="utf-8"),
        script=assets.joinpath("report.js").read_text(encoding="utf-8"),
        payload=payload,
        jobs=len(jobs),
        targets=sum(job.target for job in jobs.values()),
        switches=switch_count,
        baseline=format_seconds(baseline),
        current=format_seconds(current),
        savings=format_seconds(baseline - current),
        floor=format_seconds(segments[0].fixed_ms),
        path="\n".join(initial_jobs),
        switches_html="".join(switch_buttons),
        table="\n".join(table_rows),
    )
