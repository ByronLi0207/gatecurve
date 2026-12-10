# gatecurve

Gatecurve helps people who maintain CI pipelines estimate how much sooner a run would finish if selected jobs got faster, and which jobs would hold it up next.

![The report for the built-in example: pipeline duration against the remaining share of the target jobs' time, with the critical path at the selected speedup.](docs/gatecurve-report.png)

## Install

Use Python 3.9 or newer and Git. The base package has no runtime dependencies. On macOS or Linux, create and activate a virtual environment:

```sh
python3 -m venv .venv
. .venv/bin/activate
pip install git+https://github.com/ByronLi0207/gatecurve
```

## Analyze a workflow

Save the following as `workflow.json`. Set `target` to `true` for jobs you want to speed up.

```json
{
  "jobs": [
    {"id": "build", "duration_ms": 300000, "needs": [], "target": true},
    {"id": "lint", "duration_ms": 90000, "needs": [], "target": false},
    {"id": "test", "duration_ms": 120000, "needs": ["build"], "target": false},
    {"id": "deploy", "duration_ms": 30000, "needs": ["test", "lint"], "target": false}
  ]
}
```

```sh
gatecurve analyze workflow.json --output-dir out
```

```text
Modeled pipeline time: 450 s. Limited by: build > test > deploy
Open report: out/report.html

Target jobs: build

With unlimited speedup the pipeline approaches 150 s.
```

The estimate speeds up only the build. Even an instant build leaves 150 seconds of work.
The HTML report opens at 2× speedup, with a modeled time of 300 seconds. Select **Baseline** to see the 450-second view below.

<img src="docs/quickstart-report.png" alt="The four-job report at its 450-second baseline, limited by build, test, and deploy." width="680">

## More commands

| Task | Command | Guide |
| --- | --- | --- |
| Try the built-in example | `gatecurve demo` | [Built-in example](docs/usage.md#try-the-built-in-example) |
| Share results from a timing spreadsheet | `gatecurve analyze release-workflow.csv --format markdown --output-dir out` | Save [release-workflow.csv](examples/release-workflow.csv) in your working directory. [Timing spreadsheet](docs/usage.md#analyze-a-timing-spreadsheet) |
| Estimate when a release gate will finish | `gatecurve analyze examples/release-gate.csv --speedup 1.25 --finish-at release-gate --format markdown` | Run from the repository checkout root. [Release gate](docs/usage.md#estimate-a-speedup-at-a-release-gate) |
| Compare two speedups across release runs | `gatecurve compare-runs examples/weekly-ci-jobs.csv --needs examples/weekly-release-needs.json --finish-at release-gate --scenario Cache 1.5 image-amd64 --scenario Shards 1.25 integration-01 integration-02 integration-03 integration-04 --cache-job image-amd64 --output weekly.csv --format markdown` | Run from the repository checkout root. [Weekly comparison](docs/usage.md#compare-speedups-across-release-runs) |
| Prepare local Actions exports for a release comparison | `gatecurve prepare-runs examples/monthly-release/runs.jsonl --workflow examples/monthly-release/release.yml --cache examples/monthly-release/cache.csv --output-dir build/monthly-release` | Run from the checkout root after `python -m pip install '.[actions]'`. [Monthly release export](docs/usage.md#prepare-a-monthly-release-export) |
| Replay the archived Black run offline | `gatecurve import-actions examples/real-actions/plan.json examples/real-actions/capture.json --output build/black-input/workflow.json --provenance-output build/black-input/provenance.json && gatecurve analyze build/black-input/workflow.json --output-dir build/black --provenance build/black-input/provenance.json --title "Black CI on Windows ARM"` | Run from the repository checkout root. [Offline replay](examples/real-actions/README.md#reproduce-offline) |
| Time a pytest-bdd release | `gatecurve analyze examples/pytest-bdd/workflow.json --provenance examples/pytest-bdd/provenance.json --output-dir out` | Run from the repository checkout root. [pytest-bdd case](docs/case-pytest-bdd.md) |

See the guides to [public Actions capture](docs/actions.md) and [report verification and scale checks](docs/method.md).

## Input format

- Use workflow JSON with a `jobs` array or a UTF-8 timing CSV with `id,duration_s,needs,target` headers.
- Give each job a unique ID. Dependencies refer to job IDs and must form an acyclic graph.
- Use integer `duration_ms` in JSON and `duration_s` in CSV. Durations must be exact to the millisecond.
- Mark the jobs to speed up with `target`. In CSV, separate dependencies with semicolons.

## What it assumes

- Job durations are fixed numbers. Real runs vary, so use typical values.
- Every job starts as soon as its dependencies finish. Waiting for a free runner is not modeled.
- All target jobs speed up by the same factor.
- Inputs can have 1 to 10,000 jobs, up to 200,000 dependencies, and up to 1,000,000,000,000 ms per job.

## Tests

From a checkout with the test dependencies installed, run `python -m pytest -q`. See [test setup](docs/usage.md#set-up-and-run-the-tests).

MIT license.

[The Black example](examples/real-actions/README.md) shows a 291-second modeled baseline and a 295-second observed span. Making the Windows ARM test about 1.54 times faster cuts the modeled time to 193 seconds. The other Windows test then sets the finish time.

Developed with AI coding assistants under the author's direction.
