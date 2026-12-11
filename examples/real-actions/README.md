# A real CI run from Black

In this run, the Python 3.11 test on `windows-11-arm` took 278 seconds. The coverage job waited for every matrix test and took another 13 seconds. Gatecurve models a 291-second baseline for all 28 jobs. At about 1.54× speedup, the target job ties with the Python 3.11 test on `windows-latest`. From that point the model stays at 193 seconds, saving 98 seconds.

| Measurement | Result |
| --- | ---: |
| Archive span from first job start to last job finish | 295 s |
| Dependency-only model at observed job durations | 291 s |
| Switch to the other Windows test | about 1.54× |
| Dependency-only model at 2× for the slowest job | 193 s |
| Dependency-only floor with that job set to zero time | 193 s |

The earliest observed job started at 21:47:08 UTC. The targeted test began one second later. Coverage began three seconds after that test finished, and it was the last job to finish at 21:52:03 UTC. Those four seconds account for the gap in this archive. The model assumes unlimited runners and starts each job as soon as its prerequisites finish.

Three successful first attempts used the same workflow definition and target job. The modeled switch ranged from about 1.27× to 1.54× and the shortest modeled time ranged from 193 to 234 seconds. The other Windows test that controlled completion varied between Python 3.11 and 3.12.

| Black run | Observed span | Modeled baseline | Shortest modeled time | Switch |
| --- | ---: | ---: | ---: | ---: |
| [Nov 25](https://github.com/psf/black/actions/runs/45524587923/attempts/1) | 298 s | 294 s | 234 s | 1.27× |
| [Nov 27](https://github.com/psf/black/actions/runs/46072515738/attempts/1) | 295 s | 291 s | 193 s | 1.54× |
| [Dec 1](https://github.com/psf/black/actions/runs/46689770059/attempts/1) | 314 s | 310 s | 211 s | 1.51× |

## Reproduce offline

Install Gatecurve as shown in the [README](../../README.md#install). Run from the checkout root. The bundled archive carries every job from this attempt. The plan maps the archived display names to unique local IDs and expands the workflow's `needs: test` into every test matrix cell. A PyPy Windows ARM cell is excluded by the source matrix. The four `uvloop` rows are independent in this push.

```sh
gatecurve import-actions examples/real-actions/plan.json \
  examples/real-actions/capture.json --output build/black-input/workflow.json \
  --provenance-output build/black-input/provenance.json
gatecurve analyze build/black-input/workflow.json --output-dir build/black \
  --provenance build/black-input/provenance.json --title "Black CI on Windows ARM"
```

```text
Imported 28 jobs to build/black-input/workflow.json
Provenance   build/black-input/provenance.json
Modeled pipeline time: 291 s. Limited by: test (3.11, windows-11-arm) > coveralls-finish
Observed job span: 295 s (first job start to last job finish).
Open report: build/black/report.html

Target jobs: test (3.11, windows-11-arm)

Speedup of target jobs  Pipeline time  Then limited by
about 1.54x             193 s          test (3.11, windows-latest) > coveralls-finish

Beyond the last switch, the pipeline stays at 193 s. Use --details for the exact speedup.
```

Open `build/black/report.html` and use the exact switch picker to see both paths at the switch. Add `--details` to the analysis command to save a certificate, then run `gatecurve verify --output-dir build/black --check-report` to check the model and report.

## Replay all three attempts

Run the commands above for Nov 27. For the other two dates, use the same reviewed plan with each archived attempt. Each report gives the observed span, modeled baseline, shortest modeled time, and switch shown in the table.

```sh
gatecurve import-actions examples/real-actions/plan.json \
  examples/real-actions/comparison/capture-45524587923.json \
  --output build/black-nov25-input/workflow.json \
  --provenance-output build/black-nov25-input/provenance.json
gatecurve analyze build/black-nov25-input/workflow.json --output-dir build/black-nov25 \
  --provenance build/black-nov25-input/provenance.json

gatecurve import-actions examples/real-actions/plan.json \
  examples/real-actions/comparison/capture-46689770059.json \
  --output build/black-dec01-input/workflow.json \
  --provenance-output build/black-dec01-input/provenance.json
gatecurve analyze build/black-dec01-input/workflow.json --output-dir build/black-dec01 \
  --provenance build/black-dec01-input/provenance.json
```

## Provenance

The bundled archive comes from the first attempt of the Black project's November 27, 2026 `test` push workflow. The attempt-specific REST response was downloaded without authentication on December 1, 2026 UTC. It returned 28 completed, successful jobs on one page and included attempt number 1 on every row. The bundled JSON keeps the exact identifiers, names, statuses, attempt numbers, and timestamps, sorted by job name. The original Black workflow is redistributed unmodified under Black's MIT license. [Attempt jobs API](https://api.github.com/repos/psf/black/actions/runs/46072515738/attempts/1/jobs?per_page=100) · [Pinned upstream source](https://github.com/psf/black/blob/573c81eb4628d376165c6c4f6e2893801c150d0f/.github/workflows/test.yml) · [Bundled workflow](upstream/test.yml) · [Black's MIT license](upstream/LICENSE)

To check the dependencies offline, inspect `needs: test` and the matrix in `upstream/test.yml`. The topology test compares the dependencies inferred from the YAML with every edge in the reviewed plan, including all 23 coverage prerequisites. Install `.[test]` to run the test, which uses PyYAML.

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
