"""Capture public Actions timing and its commit-pinned workflow."""

from hashlib import sha256
import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
import time
from urllib.error import URLError
from urllib.request import Request, urlopen

from .formats import json_text


_REPOSITORY = re.compile(r"[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+")
_COMMIT = re.compile(r"[0-9a-f]{40}")
_WORKFLOW = re.compile(r"\.github/workflows/[A-Za-z0-9_.-]+\.ya?ml")
_JOB_FIELDS = {"id", "run_id", "run_attempt", "name", "status", "conclusion", "started_at", "completed_at"}
_DOWNLOAD_LIMIT = 8 * 1024 * 1024


def read_workflow_yaml(data: bytes) -> object:
    try:
        import yaml
    except ImportError as exc:
        raise ValueError("YAML input requires the actions extra. Install with python -m pip install '.[actions]'") from exc

    class UniqueKeysLoader(yaml.SafeLoader):
        def construct_mapping(self, node, deep=False):
            mapping = super().construct_mapping(node, deep=deep)
            if len(mapping) != len(node.value):
                raise ValueError("workflow YAML contains duplicate mapping keys")
            return mapping

    try:
        return yaml.load(data, Loader=UniqueKeysLoader)
    except yaml.YAMLError as exc:
        raise ValueError("invalid workflow YAML") from exc


def _pinned_workflow(data: bytes, repository: str, run_id: int, attempt: int) -> tuple[str, str]:
    run = json.loads(data)
    if not isinstance(run, dict) or run.get("id") != run_id or run.get("run_attempt") != attempt:
        raise ValueError("the public response does not identify the requested run attempt")
    if run.get("status") != "completed" or run.get("conclusion") != "success":
        raise ValueError("capture requires a completed, successful attempt")
    sha, path = run.get("head_sha"), run.get("path")
    if not isinstance(sha, str) or not _COMMIT.fullmatch(sha):
        raise ValueError("the public run has no valid commit SHA")
    if not isinstance(path, str) or not _WORKFLOW.fullmatch(path):
        raise ValueError("the run does not identify a supported workflow file")
    head = run.get("head_repository")
    if isinstance(head, dict) and str(head.get("full_name", "")).lower() != repository.lower():
        raise ValueError("capture requires a workflow commit in the requested repository")
    return sha, path


def capture_public_attempt(repository: str, run_id: int, attempt: int, directory: Path):
    """Return the workflow bytes, reduced timings and source metadata."""
    if not _REPOSITORY.fullmatch(repository) or repository.rsplit("/", 1)[-1] in {".", ".."}:
        raise ValueError("repository must have the form OWNER/REPO")
    if run_id <= 0 or attempt <= 0:
        raise ValueError("run and attempt must be positive integers")
    cache = directory / ".capture-cache" / repository.lower() / str(run_id) / str(attempt)
    cache.mkdir(parents=True, exist_ok=True)
    last_request = None

    def get(name, url, project=None):
        nonlocal last_request
        path = cache / name
        if path.is_file():
            data = path.read_bytes()
            return project(data) if project else data
        if last_request is not None:
            time.sleep(max(0, 1 - (time.monotonic() - last_request)))
        last_request = time.monotonic()
        headers = {"User-Agent": "Gatecurve public Actions capture", "Accept": "application/vnd.github+json"}
        try:
            with urlopen(Request(url, headers=headers), timeout=20) as response:
                data = response.read(_DOWNLOAD_LIMIT + 1)
        except URLError as exc:
            raise ValueError(f"public capture request failed for {name}: {exc.reason}") from exc
        if len(data) > _DOWNLOAD_LIMIT:
            raise ValueError(f"public capture response exceeded the download limit for {name}")
        result = project(data) if project else data
        with NamedTemporaryFile(dir=cache, prefix=".response-", delete=False) as stream:
            temporary = Path(stream.name)
            try:
                stream.write(data)
                stream.close()
                temporary.replace(path)
            finally:
                temporary.unlink(missing_ok=True)
        return result

    base = f"https://api.github.com/repos/{repository}/actions/runs/{run_id}/attempts/{attempt}"
    sha, path = get("run.json", base, lambda data: _pinned_workflow(data, repository, run_id, attempt))

    pages = []
    for page in range(1, 101):
        payload = json.loads(get(f"jobs-{page}.json", f"{base}/jobs?per_page=100&page={page}"))
        if not isinstance(payload, dict):
            raise ValueError("invalid public jobs response")
        count, jobs = payload.get("total_count"), payload.get("jobs")
        if type(count) is not int or not 1 <= count <= 10_000 or not isinstance(jobs, list):
            raise ValueError("invalid public jobs response count or rows")
        rows = [
            {key: job[key] for key in sorted(_JOB_FIELDS & job.keys())}
            for job in jobs if isinstance(job, dict)
        ]
        if len(rows) != len(jobs):
            raise ValueError("invalid public job row")
        pages.append({"total_count": count, "jobs": rows})
        if page * 100 >= count:
            break
    capture = {"run_id": run_id, "run_attempt": attempt, "pages": pages}
    workflow = get(f"{sha}.yml", f"https://raw.githubusercontent.com/{repository}/{sha}/{path}")
    source = {
        "repository": repository,
        "head_sha": sha,
        "workflow_path": path,
        "attempt_url": f"https://github.com/{repository}/actions/runs/{run_id}/attempts/{attempt}",
        "run_id": run_id,
        "run_attempt": attempt,
        "workflow_sha256": sha256(workflow).hexdigest(),
        "capture_sha256": sha256(json_text(capture).encode("utf-8")).hexdigest(),
    }
    return workflow, capture, source
