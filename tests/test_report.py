from fractions import Fraction
from pathlib import Path
import re

from gatecurve.core import Job, Workflow, sweep
from gatecurve.formats import parse_workflow, read_json
from gatecurve.report import make_html


def render(jobs):
    workflow = Workflow(tuple(jobs))
    return make_html(workflow, sweep(workflow), "Report test")


def test_report_preserves_sub_millisecond_values_without_javascript():
    report = render((Job("target", 1, target=True),))
    assert 'id="current">1/2 ms</strong>' in report
    assert 'id="savings">1/2 ms saved against baseline' in report
    assert '<strong>1/2 ms</strong></li>' in report
    assert '>Modeled baseline</h2>' in report


def test_report_marks_approximation_and_keeps_exact_milliseconds():
    report = render((Job("target", 2001, target=True),))
    assert 'id="current">≈ 1 s (2,001/2 ms)</strong>' in report


def test_report_numbers_seven_regimes_and_combines_half_switch_preset():
    fixture = Path(__file__).resolve().parents[1] / "examples" / "seven-regimes-workflow.json"
    workflow = parse_workflow(read_json(fixture))
    segments = sweep(workflow)
    assert len(segments) == 7
    assert Fraction(1, 2) in {segment.lo for segment in segments}
    report = make_html(workflow, segments, "Report test")
    assert re.findall(r'data-point="([^"\n]+)"', report).count("1/2") == 1
    assert "2× · switch 1/2" in report
    labels = re.findall(r'<span class="regime">Regime (\d+)</span>', report)
    assert labels == list(map(str, range(1, 8)))
    assert "Regimes 2 and 3 tie at this point." in report
