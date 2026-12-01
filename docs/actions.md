# Capture a GitHub Actions attempt

Gatecurve works offline with an expanded dependency plan and an archive of one completed attempt. The example commands below read an existing public run without signing in. They keep each downloaded page in a local cache so a failed request can be retried without refetching earlier pages. Use the checked-in [Black example](../examples/real-actions/README.md) to reproduce the result offline.

## Export the attempt

Run this from the project root in a POSIX shell with Python 3.9 or newer and curl. Change the repository, run ID, and attempt number for a different public run. The jobs endpoint includes a total count and supports up to 100 jobs per response page. [GitHub workflow jobs REST reference](https://docs.github.com/en/rest/actions/workflow-jobs#list-jobs-for-a-workflow-run-attempt)

```sh
set -e
repo=psf/black
run=46072515738
attempt=1
cache="build/actions-capture/${repo}/${run}/${attempt}"
mkdir -p "$cache"

page=1
while :; do
  file="$cache/page-$page.json"
  if [ ! -s "$file" ]; then
    curl --fail --silent --show-error --max-time 30 \
      -H 'Accept: application/vnd.github+json' \
      "https://api.github.com/repos/$repo/actions/runs/$run/attempts/$attempt/jobs?per_page=100&page=$page" \
      -o "$file.tmp"
    mv "$file.tmp" "$file"
    sleep 1
  fi
  pages=$(python -c 'import json, sys; print((json.load(open(sys.argv[1]))["total_count"] + 99) // 100)' "$file")
  [ "$page" -lt "$pages" ] || break
  page=$((page + 1))
done

python - "$cache" "$run" "$attempt" "$page" <<'PY'
import json
import sys
from pathlib import Path

cache = Path(sys.argv[1])
run, attempt, page_count = map(int, sys.argv[2:])
fields = {
    "id", "run_id", "run_attempt", "name", "status", "conclusion",
    "started_at", "completed_at",
}
pages = []
for page in range(1, page_count + 1):
    source = json.loads((cache / f"page-{page}.json").read_text())
    rows = [{key: value for key, value in job.items() if key in fields} for job in source["jobs"]]
    pages.append({"jobs": rows, "total_count": source["total_count"]})
payload = {"run_id": run, "run_attempt": attempt, "pages": pages}
(cache / "capture.json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
PY
```

`capture.json` keeps only job identity and timing facts. Raw cached responses can contain runner names and other metadata. Keep those cached pages local. Rerun the snippet with the same settings after a request failure. If a run was still changing when you started the capture, select a fresh cache directory once it finishes.

## Expand the plan

Draft from the captured job names before transcribing dependencies.

```sh
gatecurve draft-actions-plan capture.json --output plan.json
```

Review the draft against the archived workflow. Each generated `job-<id>` uses the recorded job ID. Fill in all `needs` edges and set `target` on the jobs whose speedup you want to model.

Each plan row uses a unique local ID and the exact, case-sensitive display name in GitHub's job response. Expand matrix entries into individual rows. In the Black example, a coverage job depending on the matrix needs all 23 test IDs, including the two Windows Python 3.11 rows. Use the workflow file at the run's commit to determine dependencies. The `needs` array refers to local IDs, while `target` selects the tasks subjected to the shared speedup. [Black dependency plan](../examples/real-actions/plan.json)

Choose an attempt and plan whose job names match one-to-one and whose jobs all completed successfully. If an attempt contains skipped jobs, duplicate display names, or a partial rerun, use a fully expanded successful attempt that matches your scope. An import error can also flag a declared dependency whose prerequisite completed after the dependent started.

The importer checks supplied row totals and identity uniqueness. When the REST response omits per-row `run_attempt`, the attempt number in the envelope is caller-supplied provenance from the URL. Keep the capture URL with the archive to document the source of its pages. For an observed first-to-last job span, subtract the earliest job start from the latest job completion. The modeled baseline sums job durations along the declared longest dependency path with unlimited runners. It excludes timing gaps such as waits for runners.


To show the observed span next to the modeled baseline, save a timing sidecar with
`import-actions --provenance-output provenance.json` and pass it to `analyze --provenance provenance.json`.
The sidecar includes the recorded run ID, attempt when available, and first-start-to-last-finish span.
Its workflow digest checks that the timing sidecar accompanies the imported workflow. Keep the
source URL and archive with the sidecar to document where the timestamps came from.
