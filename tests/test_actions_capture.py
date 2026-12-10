from email.message import Message
import io
import json
import sys
from urllib.error import HTTPError

import pytest

from gatecurve import actions_capture
from gatecurve.cli import main


_REPOSITORY = "sample/project"
_ATTEMPT_URL = f"https://api.github.com/repos/{_REPOSITORY}/actions/runs/12/attempts/2"
_SHA = "a" * 40
_WORKFLOW_PATH = ".github/workflows/test.yml"
_WORKFLOW_BYTES = b"jobs:\n  tests:\n    runs-on: ubuntu-latest\n"
_RUN = {
    "id": 12, "run_attempt": 2, "head_sha": _SHA, "path": _WORKFLOW_PATH,
    "status": "completed", "conclusion": "success",
}


def _job(job_id, **changes):
    return {
        "id": job_id,
        "run_id": 12,
        "run_attempt": 2,
        "name": f"job {job_id}",
        "status": "completed",
        "conclusion": "success",
        "started_at": "2026-01-01T00:00:00Z",
        "completed_at": "2026-01-01T00:00:01Z",
        **changes,
    }


def _jobs_url(page):
    return f"{_ATTEMPT_URL}/jobs?per_page=100&page={page}"


def _mock_attempt(monkeypatch, jobs):
    calls = []
    responses = {
        _ATTEMPT_URL: [json.dumps(_RUN).encode()],
        f"https://raw.githubusercontent.com/{_REPOSITORY}/{_SHA}/{_WORKFLOW_PATH}": [_WORKFLOW_BYTES],
        **{
            _jobs_url(page): [value if isinstance(value, bytes) else json.dumps(value).encode() for value in values]
            for page, values in jobs.items()
        },
    }

    def fetch(request, *, timeout):
        calls.append(request.full_url)
        return io.BytesIO(responses[request.full_url].pop(0))

    monkeypatch.setattr(actions_capture, "urlopen", fetch)
    monkeypatch.setattr(actions_capture.time, "sleep", lambda delay: None)
    return calls


def test_public_capture_reuses_cached_responses_and_reduces_job_fields(tmp_path, monkeypatch):
    calls, sleeps = [], []
    repo = "sample/project"
    base = f"https://api.github.com/repos/{repo}/actions/runs/12/attempts/2"
    sha = "a" * 40
    path = ".github/workflows/test.yml"
    workflow = b"jobs:\n  tests:\n    runs-on: ubuntu-latest\n"
    expected = {
        base: json.dumps({
            "id": 12, "run_attempt": 2, "head_sha": sha, "path": path,
            "status": "completed", "conclusion": "success",
        }).encode(),
        f"{base}/jobs?per_page=100&page=1": json.dumps({
            "total_count": 1, "jobs": [_job(14, runner_name="extra")],
        }).encode(),
        f"https://raw.githubusercontent.com/{repo}/{sha}/{path}": workflow,
    }

    def fetch(request, *, timeout):
        assert timeout == 20
        assert not request.has_header("Authorization")
        calls.append(request.full_url)
        return io.BytesIO(expected[request.full_url])

    monkeypatch.setattr(actions_capture, "urlopen", fetch)
    monkeypatch.setattr(actions_capture.time, "sleep", sleeps.append)
    monkeypatch.setattr(actions_capture.time, "monotonic", lambda: 0)
    first = actions_capture.capture_public_attempt(repo, 12, 2, tmp_path)
    assert first[0] == workflow
    assert first[1]["pages"][0]["jobs"] == [_job(14)]
    assert first[2]["head_sha"] == sha
    assert first[2]["attempt_url"].endswith("/runs/12/attempts/2")
    assert calls == list(expected)
    assert sleeps == [1, 1]
    assert actions_capture.capture_public_attempt(repo, 12, 2, tmp_path) == first
    assert calls == list(expected)


@pytest.mark.parametrize(("status", "reason", "headers", "message", "retry"), [
    (
        403, "rate limit exceeded",
        {"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1796918400"},
        "API rate limit exceeded.",
        "Retry after 2026-12-10 16:00:00 UTC.",
    ),
    (
        429, "Too Many Requests", {"Retry-After": "120"},
        "You have exceeded a secondary rate limit.",
        "Retry after 120 seconds.",
    ),
    (
        403, "Forbidden", {"x-ratelimit-remaining": "59"},
        "You have exceeded a secondary rate limit.",
        "Wait at least 60 seconds before retrying.",
    ),
    (403, "Forbidden", {"x-ratelimit-remaining": "59"}, "Access denied.", None),
])
def test_capture_cli_explains_how_to_recover_from_rate_limits(
    tmp_path, monkeypatch, capsys, status, reason, headers, message, retry,
):
    response_headers = Message()
    for name, value in headers.items():
        response_headers[name] = value

    def fetch(request, *, timeout):
        assert request.full_url == "https://api.github.com/repos/psf/black/actions/runs/46072515738/attempts/1"
        response = io.BytesIO(json.dumps({"message": message}).encode())
        raise HTTPError(request.full_url, status, reason, response_headers, response)

    monkeypatch.setattr(actions_capture, "urlopen", fetch)
    monkeypatch.chdir(tmp_path)
    assert main(["capture-actions-plan", "psf/black", "46072515738", "1",
                 "--output-dir", "build/actions-capture"]) == 2

    error = capsys.readouterr().err
    offline = "https://github.com/ByronLi0207/gatecurve/blob/main/examples/real-actions/README.md#reproduce-offline"
    assert error.startswith(f"gatecurve: error: public capture request failed for run.json: {reason}")
    if retry is None:
        assert error == "gatecurve: error: public capture request failed for run.json: Forbidden\n"
    else:
        assert retry in error
        assert offline in error
    assert not list(tmp_path.rglob("run.json"))


@pytest.mark.parametrize("bad_response", [
    b"not json",
    {"total_count": 1, "jobs": {}},
    {"total_count": 2, "jobs": [_job(1)]},
    {"total_count": 1, "jobs": [_job(1, run_id=13)]},
    {"total_count": 1, "jobs": [_job(1, run_attempt=3)]},
    {"total_count": 1, "jobs": [_job(1, started_at="invalid")]},
    {"total_count": 2, "jobs": [_job(1), _job(1, name="different name")]},
])
def test_public_capture_retries_after_an_invalid_success_response(tmp_path, monkeypatch, bad_response):
    good_response = {"total_count": 1, "jobs": [_job(1)]}
    calls = _mock_attempt(monkeypatch, {1: [bad_response, good_response]})

    with pytest.raises(ValueError):
        actions_capture.capture_public_attempt(_REPOSITORY, 12, 2, tmp_path)

    assert not list(tmp_path.rglob("jobs-1.json"))
    assert list(tmp_path.rglob("run.json"))
    _, capture, _ = actions_capture.capture_public_attempt(_REPOSITORY, 12, 2, tmp_path)
    assert capture["pages"] == [good_response]
    assert calls.count(_ATTEMPT_URL) == 1
    assert calls.count(_jobs_url(1)) == 2


def test_public_capture_replaces_an_invalid_cached_page(tmp_path, monkeypatch):
    page = tmp_path / ".capture-cache" / _REPOSITORY / "12" / "2" / "jobs-1.json"
    page.parent.mkdir(parents=True)
    page.write_text('{"total_count": 1, "jobs": []}')
    good_response = {"total_count": 1, "jobs": [_job(1)]}
    calls = _mock_attempt(monkeypatch, {1: [good_response]})

    _, capture, _ = actions_capture.capture_public_attempt(_REPOSITORY, 12, 2, tmp_path)

    assert capture["pages"] == [good_response]
    assert json.loads(page.read_bytes()) == good_response
    assert calls.count(_jobs_url(1)) == 1


@pytest.mark.parametrize("invalid_page", [
    {"total_count": 102, "jobs": [_job(101), _job(102)]},
    {"total_count": 101, "jobs": [_job(1)]},
    {"total_count": 101, "jobs": [_job(101, name="job 1")]},
])
def test_public_capture_reuses_good_pages_after_a_later_page_fails(tmp_path, monkeypatch, invalid_page):
    first_page = {"total_count": 101, "jobs": [_job(index) for index in range(1, 101)]}
    last_page = {"total_count": 101, "jobs": [_job(101)]}
    calls = _mock_attempt(monkeypatch, {1: [first_page], 2: [invalid_page, last_page]})

    with pytest.raises(ValueError):
        actions_capture.capture_public_attempt(_REPOSITORY, 12, 2, tmp_path)

    assert list(tmp_path.rglob("jobs-1.json"))
    assert not list(tmp_path.rglob("jobs-2.json"))
    _, capture, _ = actions_capture.capture_public_attempt(_REPOSITORY, 12, 2, tmp_path)
    assert capture["pages"] == [first_page, last_page]
    assert calls.count(_jobs_url(1)) == 1
    assert calls.count(_jobs_url(2)) == 2


def test_public_capture_does_not_cache_an_in_progress_attempt(tmp_path, monkeypatch):
    response = b'{"id": 12, "run_attempt": 2, "status": "in_progress"}'
    monkeypatch.setattr(actions_capture, "urlopen", lambda request, timeout: io.BytesIO(response))
    with pytest.raises(ValueError, match="completed, successful attempt"):
        actions_capture.capture_public_attempt("sample/project", 12, 2, tmp_path)
    assert not list(tmp_path.rglob("run.json"))


def test_workflow_yaml_rejects_duplicate_job_keys():
    data = b"jobs:\n  tests: {}\n  tests: {}\n"
    with pytest.raises(ValueError, match=r"duplicate mapping key at line 3, column 3.*Remove or combine"):
        actions_capture.read_workflow_yaml(data)


def test_invalid_workflow_yaml_reports_where_to_fix_indentation():
    data = b"name: package\njobs:\n  lint:\n    runs-on: ubuntu-latest\n   needs: build\n"
    with pytest.raises(ValueError, match=r"invalid workflow YAML at line 5, column 4.*Check the indentation"):
        actions_capture.read_workflow_yaml(data)


def test_missing_actions_extra_points_to_an_install_command_outside_the_checkout(monkeypatch):
    monkeypatch.setitem(sys.modules, "yaml", None)
    with pytest.raises(ValueError, match=r"actions extra.*pip install .*gatecurve\[actions\] @ git\+https://github\.com/"):
        actions_capture.read_workflow_yaml(_WORKFLOW_BYTES)
