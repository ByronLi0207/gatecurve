import io
import json

import pytest

from gatecurve import actions_capture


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
            "total_count": 1, "jobs": [{"id": 14, "run_id": 12, "runner_name": "extra"}],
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
    assert first[1]["pages"][0]["jobs"] == [{"id": 14, "run_id": 12}]
    assert first[2]["head_sha"] == sha
    assert first[2]["attempt_url"].endswith("/runs/12/attempts/2")
    assert calls == list(expected)
    assert sleeps == [1, 1]
    assert actions_capture.capture_public_attempt(repo, 12, 2, tmp_path) == first
    assert calls == list(expected)


def test_public_capture_does_not_cache_an_in_progress_attempt(tmp_path, monkeypatch):
    response = b'{"id": 12, "run_attempt": 2, "status": "in_progress"}'
    monkeypatch.setattr(actions_capture, "urlopen", lambda request, timeout: io.BytesIO(response))
    with pytest.raises(ValueError, match="completed, successful attempt"):
        actions_capture.capture_public_attempt("sample/project", 12, 2, tmp_path)
    assert not list(tmp_path.rglob("run.json"))


def test_workflow_yaml_rejects_duplicate_job_keys():
    data = b"jobs:\n  tests: {}\n  tests: {}\n"
    with pytest.raises(ValueError, match="duplicate"):
        actions_capture.read_workflow_yaml(data)
