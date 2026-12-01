# A real CI run from Black

In this run, the Python 3.11 test on `windows-11-arm` took 278 seconds. The coverage job waited for every matrix test and took another 13 seconds. Gatecurve models a 291-second baseline for all 28 jobs. A speedup of exactly `139/90x` on the slowest test would put it in a tie with the Python 3.11 test on `windows-latest`. At 2x, the model reaches its 193-second floor, a saving of 98 seconds. Further work on Windows ARM alone would leave the `windows-latest` test and coverage chain controlling completion.

| Measurement | Result |
| --- | ---: |
| Archive span from first job start to last job finish | 295 s |
| Dependency-only model at observed job durations | 291 s |
| Switch to the other Windows test | 139/90x |
| Dependency-only model at 2x for the slowest job | 193 s |
| Dependency-only floor with that job set to zero time | 193 s |

The earliest observed job started at 21:47:08 UTC. The targeted test began one second later. Coverage began three seconds after that test finished, and it was the last job to finish at 21:52:03 UTC. Those four seconds account for the gap in this archive. The model assumes unlimited runners and starts each job as soon as its prerequisites finish. Three first attempts with byte-identical workflow definitions reached the modeled floor before 2x. The floor witness varied between Windows 3.11 and 3.12. [Three-run comparison](comparison/README.md)

## Reproduce offline

Run from the Gatecurve checkout root. The bundled archive carries every job from this attempt. The plan maps the archived display names to unique local IDs and expands the workflow's `needs: test` into every test matrix cell. A PyPy Windows ARM cell is excluded by the source matrix. The four `uvloop` rows are independent in this push.

```sh
import_dir=build/black-import
python -m gatecurve import-actions examples/real-actions/plan.json \
  examples/real-actions/capture.json --output-dir "$import_dir"
generation=$(python -c 'import json, sys; print(json.load(open(sys.argv[1]))["generation"])' "$import_dir/current.json")
python -m gatecurve analyze "$import_dir/$generation/workflow.json" --output-dir build/black \
  --provenance "$import_dir/$generation/provenance.json" --title "Black CI on Windows ARM"
python -m gatecurve verify --output-dir build/black --check-report
```

Open `build/black/report.html` to inspect the curve and both witnesses at the exact switch. The offline replay checks that the timing projection joins to the reviewed dependency graph and verifies the resulting curve certificate. CI also compares the generated file against the checked-in report. [Offline report](report.html)

## Provenance

The observed jobs came from the first attempt of the Black project's November 27, 2026 `test` push workflow, at commit `573c81eb4628d376165c6c4f6e2893801c150d0f`. The attempt-specific REST response was downloaded without authentication on December 1, 2026 UTC. It returned 28 completed, successful jobs on one page and included attempt number 1 on every row. The bundled JSON keeps the exact identifiers, names, statuses, attempt numbers, and timestamps, sorted by job name. The original Black workflow is redistributed unmodified under Black's MIT license. The replay metadata records the attempt URL and SHA-256 digests for the workflow, capture, and reviewed plan. [Replay metadata](replay.json) · [Public run](https://github.com/psf/black/actions/runs/46072515738/attempts/1) · [Attempt jobs API](https://api.github.com/repos/psf/black/actions/runs/46072515738/attempts/1/jobs?per_page=100) · [Pinned upstream source](https://github.com/psf/black/blob/573c81eb4628d376165c6c4f6e2893801c150d0f/.github/workflows/test.yml) · [Bundled workflow](upstream/test.yml) · [Black's MIT license](upstream/LICENSE)

To audit the topology offline, inspect `needs: test` and the matrix in `upstream/test.yml`. The topology test checks the recorded workflow digest and compares the dependencies inferred from the YAML with every edge in the reviewed plan, including all 23 coverage prerequisites. Install `.[test]` to run the test, which uses PyYAML.

```sh
python -m pytest -q tests/test_actions_topology.py::test_pinned_black_workflow_matches_the_bundled_reviewed_plan
```

To check the preserved data against GitHub while it is available, retrieve the public page into an ignored build directory and compare its projected fields with the checked-in archive. For another run, retain every page returned by the attempt-specific endpoint. [GitHub job endpoint documentation](https://docs.github.com/en/rest/actions/workflow-jobs#list-jobs-for-a-workflow-run-attempt) · [REST pagination documentation](https://docs.github.com/en/rest/using-the-rest-api/using-pagination-in-the-rest-api).

```sh
mkdir -p build/real-actions
curl --fail --silent --show-error 'https://api.github.com/repos/psf/black/actions/runs/46072515738/attempts/1/jobs?per_page=100' -o build/real-actions/source-jobs.json
python - <<'PY'
import json
from pathlib import Path

source = json.loads(Path("build/real-actions/source-jobs.json").read_text())
archive = json.loads(Path("examples/real-actions/capture.json").read_text())
fields = ("id", "run_id", "run_attempt", "name", "status", "conclusion",
          "started_at", "completed_at")
rows = [
    {field: job[field] for field in fields if field in job}
    for job in sorted(source["jobs"], key=lambda job: job["name"])
]
assert archive["pages"] == [{"total_count": source["total_count"], "jobs": rows}]
print(f"Matched all {len(rows)} public job rows.")
PY
```
