"""Capture public Actions timing and its commit-pinned workflow."""

from datetime import datetime, timezone
from hashlib import sha256
from http.client import HTTPException
import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .actions import _read_archive
from .formats import json_text


_REPOSITORY = re.compile(r"[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+")
_COMMIT = re.compile(r"[0-9a-f]{40}")
_WORKFLOW = re.compile(r"\.github/workflows/[A-Za-z0-9_.-]+\.ya?ml")
_JOB_FIELDS = {"id", "run_id", "run_attempt", "name", "status", "conclusion", "started_at", "completed_at"}
_DOWNLOAD_LIMIT = 8 * 1024 * 1024
_MAX_JOBS = 10_000
_PAGE_SIZE = 100


def read_workflow_yaml(data: bytes, *, actions_scalars=False) -> object:
    try:
        import yaml
    except ImportError as exc:
        raise ValueError(
            "YAML input requires the actions extra. Install with "
            "python -m pip install 'gatecurve[actions] @ git+https://github.com/ByronLi0207/gatecurve'"
        ) from exc

    class UniqueKeysLoader(yaml.SafeLoader):
        def construct_mapping(self, node, deep=False):
            mapping = super().construct_mapping(node, deep=deep)
            if len(mapping) != len(node.value):
                seen = set()
                for key_node, _ in node.value:
                    key = self.construct_object(key_node, deep=deep)
                    if key in seen:
                        mark = key_node.start_mark
                        raise ValueError(
                            f"workflow YAML contains a duplicate mapping key at line {mark.line + 1}, "
                            f"column {mark.column + 1}. Remove or combine the repeated key."
                        )
                    seen.add(key)
            return mapping

    if actions_scalars:
        # Actions uses YAML 1.2 spellings. In particular, `on` and `off` are strings.
        prefix = "tag:yaml.org,2002:"
        scalar_types = {
            "bool": (re.compile(r"^(true|True|TRUE|false|False|FALSE)$"), "tTfF", "Boolean (true or false)"),
            "int": (re.compile(r"^[-+]?([0-9]+|0o[0-7]+|0x[0-9a-fA-F]+)$"), "-+0123456789", "integer"),
            "float": (
                re.compile(
                    r"^[-+]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][-+]?[0-9]+)?$"
                    r"|^[-+]?\.(?:inf|Inf|INF)$|^[-+]?\.(?:nan|NaN|NAN)$"
                ),
                "-+0123456789.",
                "floating-point number",
            ),
        }
        replaced = {prefix + kind for kind in (*scalar_types, "timestamp")}
        UniqueKeysLoader.yaml_implicit_resolvers = {
            char: [(tag, pattern) for tag, pattern in rules if tag not in replaced]
            for char, rules in yaml.SafeLoader.yaml_implicit_resolvers.items()
        }

        def construct_actions_scalar(loader, node):
            text = loader.construct_scalar(node)
            kind = node.tag.removeprefix(prefix)
            pattern, _, description = scalar_types[kind]
            # Explicit tags bypass implicit resolution, so validate them here too.
            if pattern.fullmatch(text) is None:
                mark = node.start_mark
                raise ValueError(
                    f"workflow YAML at line {mark.line + 1}, column {mark.column + 1}: "
                    f"expected a valid {description} for !!{kind}."
                )
            if kind == "bool":
                return text.lower() == "true"
            if kind == "int":
                base = {"0o": 8, "0x": 16}.get(text.lstrip("-+")[:2], 10)
                return int(text, base)
            return loader.construct_yaml_float(node)

        for kind, (pattern, initials, _) in scalar_types.items():
            UniqueKeysLoader.add_implicit_resolver(prefix + kind, pattern, initials)
            UniqueKeysLoader.add_constructor(prefix + kind, construct_actions_scalar)

    try:
        return yaml.load(data, Loader=UniqueKeysLoader)
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        location = f" at line {mark.line + 1}, column {mark.column + 1}" if mark is not None else ""
        raise ValueError(f"invalid workflow YAML{location}. Check the indentation and YAML syntax.") from exc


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


def _jobs_page(data, page, run_id, attempt, count_from_first_page, seen_ids, seen_names):
    try:
        payload = json.loads(data)
    except (ValueError, RecursionError) as exc:
        raise ValueError(f"public jobs page {page} must contain a valid JSON response") from exc
    if not isinstance(payload, dict):
        raise ValueError(f"public jobs page {page} must contain a JSON object")
    count, jobs = payload.get("total_count"), payload.get("jobs")
    if type(count) is not int or not 1 <= count <= _MAX_JOBS or not isinstance(jobs, list):
        raise ValueError(f"invalid public jobs response count or rows on page {page}")
    if count_from_first_page is not None and count != count_from_first_page:
        raise ValueError(f"public jobs page {page} disagrees with the first page's total_count")
    expected = min(_PAGE_SIZE, count - (page - 1) * _PAGE_SIZE)
    if expected <= 0 or len(jobs) != expected:
        raise ValueError(f"public jobs page {page} must contain {expected} rows, got {len(jobs)}")
    if any(not isinstance(job, dict) for job in jobs):
        raise ValueError(f"invalid public job row on page {page}")

    rows = [{key: job[key] for key in sorted(_JOB_FIELDS & job.keys())} for job in jobs]
    # Validate the rows as one page of their own. The REST total above counts the full run.
    timings = _read_archive({
        "run_id": run_id, "run_attempt": attempt,
        "pages": [{"total_count": len(rows), "jobs": rows}],
    }).jobs
    if seen_names.intersection(timings) or any(job.id in seen_ids for job in timings.values()):
        raise ValueError(f"public jobs page {page} repeats a job identity from an earlier page")
    return {"total_count": count, "jobs": rows}


def _rate_limit_retry(error: HTTPError):
    if error.code not in {403, 429}:
        return None
    headers = error.headers or {}
    retry_after = headers.get("Retry-After", "").strip()
    if retry_after.isascii() and retry_after.isdecimal():
        return f"Retry after {retry_after} seconds."
    if headers.get("X-RateLimit-Remaining") == "0":
        try:
            reset = datetime.fromtimestamp(int(headers.get("X-RateLimit-Reset", "")), timezone.utc)
        except (ValueError, OverflowError, OSError):
            return "Retry after the GitHub rate limit resets."
        return f"Retry after {reset:%Y-%m-%d %H:%M:%S} UTC."
    if error.code == 429 or "rate limit" in str(error.reason).lower():
        return "Wait at least 60 seconds before retrying."
    if error.fp is not None:
        try:
            with error:
                payload = json.loads(error.read(8192))
        except (ValueError, OSError, HTTPException, RecursionError):
            return None
        if isinstance(payload, dict) and "rate limit" in str(payload.get("message", "")).lower():
            return "Wait at least 60 seconds before retrying."
    return None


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
            try:
                return project(data) if project else data
            except (ValueError, RecursionError):
                # A valid response replaces the rejected cache entry atomically.
                pass
        if last_request is not None:
            time.sleep(max(0, 1 - (time.monotonic() - last_request)))
        last_request = time.monotonic()
        headers = {"User-Agent": "Gatecurve public Actions capture", "Accept": "application/vnd.github+json"}
        try:
            with urlopen(Request(url, headers=headers), timeout=20) as response:
                data = response.read(_DOWNLOAD_LIMIT + 1)
        except URLError as exc:
            message = f"public capture request failed for {name}: {exc.reason}"
            retry = _rate_limit_retry(exc) if isinstance(exc, HTTPError) else None
            if retry:
                message += (
                    f". {retry} To replay the bundled Black run offline, see "
                    "https://github.com/ByronLi0207/gatecurve/blob/main/examples/real-actions/README.md#reproduce-offline"
                )
            raise ValueError(message) from exc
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
    seen_ids, seen_names = set(), set()
    total_count = None
    for page in range(1, _MAX_JOBS // _PAGE_SIZE + 1):
        payload = get(
            f"jobs-{page}.json", f"{base}/jobs?per_page={_PAGE_SIZE}&page={page}",
            lambda data: _jobs_page(data, page, run_id, attempt, total_count, seen_ids, seen_names),
        )
        pages.append(payload)
        seen_ids.update(job["id"] for job in payload["jobs"])
        seen_names.update(job["name"] for job in payload["jobs"])
        total_count = payload["total_count"]
        if page * _PAGE_SIZE >= total_count:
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
