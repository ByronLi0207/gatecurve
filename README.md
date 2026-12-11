# gatecurve

Gatecurve helps people who maintain CI pipelines estimate how much sooner a run would finish if selected jobs got faster, and which jobs would hold it up next.

## Install

Use Python 3.9 or newer and Git. The base package has no runtime dependencies. On macOS or Linux, create and activate a virtual environment:

```sh
python3 -m venv .venv
. .venv/bin/activate
pip install git+https://github.com/ByronLi0207/gatecurve
```

![The report for the built-in example: pipeline duration against the remaining share of the target jobs' time, with the critical path at the selected speedup.](docs/gatecurve-report.png)

If you have [uv](https://docs.astral.sh/uv/), you can run the command without a separate install. uv picks a suitable Python.

```sh
uvx --from git+https://github.com/ByronLi0207/gatecurve gatecurve --help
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

The HTML report opens at 2× speedup, with a modeled time of 300 seconds. Select **Baseline** to see the 450-second view below.

<img src="docs/quickstart-report.png" alt="The four-job report at its 450-second baseline, limited by build, test, and deploy." width="680">

## A real run

[The Black example](examples/real-actions/README.md) shows a 291-second modeled baseline and a 295-second observed span. Making the Windows ARM test about 1.54 times faster cuts the modeled time to 193 seconds. The other Windows test then sets the finish time.

## More commands

After [installing with pip](#install), run the demo anywhere. Run the other commands from the root of a clone.

| Task | Command |
| --- | --- |
| [Try the demo](docs/usage.md#try-the-built-in-example) | `gatecurve demo` |
| [Analyze timings](docs/usage.md#analyze-a-timing-spreadsheet) | `gatecurve analyze examples/release-workflow.csv --format markdown --output-dir out-timings` |
| [Compare release runs](docs/usage.md#compare-speedups-across-release-runs) | `gatecurve compare-runs examples/weekly-ci-jobs.csv --needs examples/weekly-release-needs.json --finish-at release-gate --scenario Cache 1.5 image-amd64 --scenario Shards 1.25 integration-01 integration-02 integration-03 integration-04 --cache-job image-amd64 --output weekly.csv --format markdown` |
| [Replay the Black run](examples/real-actions/README.md#reproduce-offline) | `gatecurve import-actions examples/real-actions/plan.json examples/real-actions/capture.json --output build/black-input/workflow.json --provenance-output build/black-input/provenance.json && gatecurve analyze build/black-input/workflow.json --output-dir build/black --provenance build/black-input/provenance.json --title "Black CI on Windows ARM"` |

See the [usage guide](docs/usage.md) for full commands and sample output.
For handoffs, see how to [prepare a monthly release export](docs/usage.md#prepare-a-monthly-release-export), [compare a month across commits](docs/usage.md#compare-a-month-across-commits), [compare release speedups with a matrix limit](docs/usage.md#compare-release-speedups-with-a-matrix-limit), [capture a public Actions run](docs/actions.md#capture-a-public-run), [verify a report](docs/method.md#verify-a-report), [replay all three Black attempts offline](examples/real-actions/README.md#replay-all-three-attempts), or [make a monthly report from saved exports](docs/usage.md#make-a-monthly-report-from-saved-exports).

## Input format

See the [workflow JSON and timing CSV formats](docs/usage.md#input-format).

## What it assumes

See the [model assumptions and input limits](docs/usage.md#model-assumptions).

## Tests

From a checkout with the test dependencies installed, run `python -m pytest -q`. See [test setup](docs/usage.md#set-up-and-run-the-tests).

MIT license.

Developed with AI coding assistants under the author's direction.
