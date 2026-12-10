from fractions import Fraction
import json
from pathlib import Path
import re

import pytest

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
    workflow = Workflow((Job("target", 3001, target=True),))
    report = make_html(workflow, sweep(workflow), "Report test", speedup=3)
    assert 'id="current">≈ 1 s (3,001/3 ms)</strong>' in report


@pytest.mark.parametrize(
    ("jobs", "expected"),
    [
        ((Job("fixed", 1000), Job("target", 1000, target=True)), "Speeding up the selected jobs saves no time."),
        ((Job("target", 1000, target=True),), "Reached only when the selected jobs take zero time."),
        ((Job("fixed", 180_000), Job("target", 278_000, target=True)), "No further savings beyond about 1.54× speedup."),
    ],
)
def test_report_shows_the_minimum_speedup_that_attains_the_floor(jobs, expected):
    report = render(jobs)
    assert f'<span class="floor-setting">{expected}</span>' in report


def test_report_keeps_the_exact_limit_and_interval_table_in_a_disclosure():
    report = render((Job("fixed", 180_000), Job("target", 278_000, target=True)))
    details = re.search(r'<details class="panel intervals">(.*?)</details>', report, re.DOTALL)
    assert details
    assert "<summary>Exact intervals</summary>" in details[1]
    assert "Savings stop at an exact speedup of 139/90×." in details[1]
    assert '<th scope="col">Critical path</th>' in details[1]
    assert "<table>" in details[1]


def test_report_renders_both_witnesses_when_the_initial_setting_is_a_tie():
    report = render((Job("target", 2000, target=True), Job("fixed", 1000)))
    primary = re.search(r'<ol class="path" id="path">(.*?)</ol>', report, re.DOTALL)[1]
    tied = re.search(r'<ol class="path" id="tied-path">(.*?)</ol>', report, re.DOTALL)
    assert '<section class="tied-witness" id="tied-witness"' in report
    assert '<span>target<small>Targeted</small></span><strong>1 s</strong>' in primary
    assert tied and '<span>fixed</span><strong>1 s</strong>' in tied[1]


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
    assert '<button class="inspect" data-segment="0" disabled' in report


def test_report_displays_observed_span_and_archive_identity_when_provided():
    provenance = {"run_id": 123456, "run_attempt": 2, "observed_span_ms": 295_000}
    report = render((Job("test", 291_000, target=True),), provenance)
    assert '>Modeled baseline</h2><strong>291 s</strong>' in report
    assert 'Observed job span <b>295 s</b>' in report
    assert 'From the first job start to the last job finish.' in report
    assert 'GitHub Actions run <b>123456</b> · Attempt <b>2</b>' in report


def test_report_marks_an_unknown_archive_attempt():
    provenance = {"run_id": 123456, "run_attempt": None, "observed_span_ms": "3001/3"}
    report = render((Job("test", 1000),), provenance)
    assert 'GitHub Actions run <b>123456</b> · Attempt unknown' in report
    assert 'Observed job span <b>≈ 1 s (3,001/3 ms)</b>' in report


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
    assert '41 jobs from prefix-0 to fixed' in report
    assert 'To see every job on a long path, select an interval and choose Show full path.' in report
    assert '<li><span>prefix-1' not in report


def test_report_escapes_optional_display_labels_and_keeps_stable_ids():
    label = "Tests <script>unsafe</script> on ARM"
    provenance = {"run_id": 123456, "run_attempt": 2, "observed_span_ms": 1000, "job_labels": {"arm-job": label}}
    report = render((Job("arm-job", 1000),), provenance)
    assert "Sidecar-supplied" not in report
    assert label not in report
    assert "Tests &lt;script&gt;unsafe&lt;/script&gt; on ARM" in report
    assert 'ID: arm-job' in report
    payload = json.loads(re.search(r'<script id="gatecurve-data" type="application/json">(.*?)</script>', report)[1])
    assert payload["jobs"]["arm-job"]["label"] == label


def test_report_shows_a_single_target_even_when_a_different_job_is_critical():
    provenance = {
        "run_id": 123456,
        "run_attempt": 2,
        "job_labels": {"arm-job": "ARM tests <release>"},
    }
    report = render((Job("arm-job", 1500, target=True), Job("other", 1000)), provenance)
    primary = re.search(r'<ol class="path" id="path">(.*?)</ol>', report, re.DOTALL)[1]
    assert "ARM tests" not in primary
    assert '<dt>Targeted</dt><dd>1</dd>' in report
    assert re.search(r'<p id="targeted-jobs"[^>]*>Target job · ARM tests &lt;release&gt;</p>', report)


def test_report_lists_only_targeted_jobs_in_the_disclosure():
    provenance = {
        "run_id": 123456,
        "run_attempt": 2,
        "job_labels": {"arm-job": "ARM & Linux tests"},
    }
    report = render(
        (Job("arm-job", 1500, target=True), Job("build", 1000, target=True), Job("other", 1000)),
        provenance,
    )
    assert '<dt>Targeted</dt><dd>2</dd>' in report
    details = re.search(r'<details id="targeted-jobs"[^>]*>(.*?)</details>', report, re.DOTALL)
    assert details
    assert re.findall(r'<li>(.*?)</li>', details[1]) == ["ARM &amp; Linux tests", "build"]


def test_report_leaves_the_target_count_at_zero_without_a_disclosure():
    report = render((Job("build", 1000),))
    assert '<dt>Targeted</dt><dd>0</dd>' in report
    assert 'id="targeted-jobs"' not in report
