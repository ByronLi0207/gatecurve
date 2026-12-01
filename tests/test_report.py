from fractions import Fraction
import json
from pathlib import Path
import re

from gatecurve.core import Job, Workflow, sweep
from gatecurve.formats import parse_workflow, read_json
from gatecurve.report import make_html


def render(jobs, provenance=None):
    workflow = Workflow(tuple(jobs))
    return make_html(workflow, sweep(workflow), "Report test", provenance=provenance)


def test_report_preserves_sub_millisecond_values_without_javascript():
    report = render((Job("target", 1, target=True),))
    assert 'id="current">1/2 ms</strong>' in report
    assert 'id="savings">1/2 ms saved against baseline' in report
    assert '<strong>1/2 ms</strong></li>' in report
    assert '>Modeled baseline</h2>' in report
    assert "Observed job span" not in report
    assert '<select id="switch-point"' not in report


def test_report_marks_approximation_and_keeps_exact_milliseconds():
    report = render((Job("target", 2001, target=True),))
    assert 'id="current">≈ 1 s (2,001/2 ms)</strong>' in report


def test_report_numbers_seven_regimes_and_lists_exact_switches_in_the_picker():
    fixture = Path(__file__).resolve().parents[1] / "examples" / "seven-regimes-workflow.json"
    workflow = parse_workflow(read_json(fixture))
    segments = sweep(workflow)
    assert len(segments) == 7
    assert Fraction(1, 2) in {segment.lo for segment in segments}
    report = make_html(workflow, segments, "Report test")
    assert re.findall(r'data-point="([^"\n]+)"', report) == ["1", "1/2", "0"]
    switches = re.findall(r'<option value="([\d/]+)"(?: selected)?>([^<]+)</option>', report)
    assert switches == [
        ("3/5", "3/5 remaining · 5/3× speedup"),
        ("1/2", "1/2 remaining · 2× speedup"),
        ("2/5", "2/5 remaining · 5/2× speedup"),
        ("3/10", "3/10 remaining · 10/3× speedup"),
        ("1/5", "1/5 remaining · 5× speedup"),
        ("1/10", "1/10 remaining · 10× speedup"),
    ]
    assert '<option value="1/2" selected>' in report
    assert '<label for="switch-point">Exact switch</label>' in report
    labels = re.findall(r'<span class="regime">Regime (\d+)</span>', report)
    assert labels == list(map(str, range(1, 8)))
    assert "Regimes 2 and 3 tie at this point." in report


def test_report_displays_observed_span_and_archive_identity_when_provided():
    provenance = {"run_id": 123456, "run_attempt": 2, "observed_span_ms": 295_000}
    report = render((Job("test", 291_000, target=True),), provenance)
    assert '>Modeled baseline</h2><strong>291 s</strong>' in report
    assert 'Observed job span <b>295 s</b>' in report
    assert 'GitHub Actions run <b>123456</b> · Attempt <b>2</b>' in report


def test_report_marks_an_unknown_archive_attempt():
    provenance = {"run_id": 123456, "run_attempt": None, "observed_span_ms": "2001/2"}
    report = render((Job("test", 1000),), provenance)
    assert 'GitHub Actions run <b>123456</b> · Attempt unknown' in report
    assert 'Observed job span <b>≈ 1 s (2,001/2 ms)</b>' in report


def test_long_witness_data_share_a_prefix_without_static_row_duplication():
    prefix = tuple(f"prefix-{index}" for index in range(40))
    jobs = [
        Job(job_id, 1, (prefix[index - 1],) if index else ())
        for index, job_id in enumerate(prefix)
    ]
    jobs.extend((Job("fixed", 5, (prefix[-1],)), Job("target", 10, (prefix[-1],), True)))
    report = render(jobs)
    payload = json.loads(re.search(r'<script id="gatecurve-data" type="application/json">(.*?)</script>', report)[1])
    assert payload["path_prefix"] == list(prefix)
    assert [segment["path"] for segment in payload["segments"]] == [["target"], ["fixed"]]
    assert '<ol class="path" id="path" hidden>' in report
    assert '41 jobs from prefix-0 to target' in report
    assert '<li><span>prefix-1' not in report


def test_report_escapes_optional_display_labels_and_keeps_stable_ids():
    label = "Tests <script>unsafe</script> on ARM"
    provenance = {"run_id": 123456, "run_attempt": 2, "observed_span_ms": 1000, "job_labels": {"arm-job": label}}
    report = render((Job("arm-job", 1000),), provenance)
    assert "Sidecar-supplied" in report
    assert label not in report
    assert "Tests &lt;script&gt;unsafe&lt;/script&gt; on ARM" in report
    assert 'ID: arm-job' in report
    payload = json.loads(re.search(r'<script id="gatecurve-data" type="application/json">(.*?)</script>', report)[1])
    assert payload["jobs"]["arm-job"]["label"] == label
