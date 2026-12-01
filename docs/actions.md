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

Continue in the same shell so `$cache` still points to the attempt exported above.

```sh
capture="$cache/capture.json"
plan="$cache/plan.json"
python -m gatecurve draft-actions-plan "$capture" --output "$plan"
```

The draft uses each exact display name and a stable `job-<id>` from the archive. Open
`"$plan"` and check the job names and dependencies against the workflow file at the run's
commit. Expand a matrix dependency to the IDs of every required matrix job. Set `target`
on the jobs you intend to accelerate. After reviewing both fields, change `"reviewed": false`
to `"reviewed": true`. An intentionally empty set of targets is valid.

For the Black attempt above, use the checked plan to replay the case immediately.

```sh
plan=examples/real-actions/plan.json
```

The Black case tests independently check the 23 matrix cells, four independent uvloop jobs,
and all 23 coverage prerequisites against the static facts in its pinned source. For another
workflow, use its pinned definition to check the edges and matrix expansion. [GitHub job dependencies](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax#jobsjob_idneeds)

## Import and verify

Each plan row must match one successful archived job by its exact, unique display name. Use
an attempt whose successful jobs match your scope, including every required prerequisite.
Different attempt pages, duplicate names, or job timestamps that contradict a declared
dependency cause import errors.

```sh
import_dir="$cache/import"
report_dir="$cache/analysis"
python -m gatecurve import-actions "$plan" "$capture" --output-dir "$import_dir"
generation=$(python -c 'import json, sys; print(json.load(open(sys.argv[1]))["generation"])' "$import_dir/current.json")
python -m gatecurve analyze "$import_dir/$generation/workflow.json" \
  --provenance "$import_dir/$generation/provenance.json" --output-dir "$report_dir"
python -m gatecurve verify --output-dir "$report_dir"
```

Open `"$report_dir/report.html"` in a browser. The import publishes its workflow and timing
sidecar together through `current.json`. Read the pointer once and use the files from that
generation. To keep explicit file destinations, use `import-actions --output workflow.json
--provenance-output provenance.json`. Those replacements are serialized and the CLI attempts
to restore earlier files if a replacement fails.

The importer checks row totals, identity uniqueness, and the run and attempt fields available
in the archive. When a row omits `run_attempt`, the envelope records the caller-supplied
attempt number from the source URL. Keep the archive and capture URL with the sidecar. The
sidecar carries display labels and the span from the earliest start to the latest finish.
The report compares this sidecar-supplied span with the modeled longest path. Gatecurve rejects
a sidecar span below that path.
