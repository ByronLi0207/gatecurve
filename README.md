# gatecurve

For a CI pipeline, gatecurve answers: if these jobs got faster, how much sooner would the whole pipeline finish, and which jobs would hold it up next?

You list the jobs with their durations and dependencies and mark the ones you could speed up. gatecurve computes the finish time for every speedup factor and each point where the bottleneck moves to a different chain of jobs.

## Install

```sh
pip install git+https://github.com/ByronLi0207/gatecurve
```

Python 3.9 or newer. The package has no dependencies.

## Use

Write the pipeline as JSON:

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
Pipeline time now: 450 s. Limited by: build > test > deploy
Target jobs: build
With unlimited speedup the pipeline approaches 150 s.
```

A larger example is built in. `gatecurve demo` prints:

```text
Pipeline time now: 350 s. Limited by: checkout > compile-native > integration > publish
Target jobs: compile-native, unit-tests, docs-build

Speedup of target jobs  Pipeline time  Then limited by
1.43x                   260 s          checkout > unit-tests > coverage > publish
2.50x                   212 s          checkout > docs-build > link-check > publish
5x                      200 s          checkout > security-scan > publish
Beyond that the target jobs no longer matter: the pipeline stays at 200 s.
```

So making the three target jobs five times faster saves 150 seconds, and nothing more can be gained from them after that.

Both commands also write `report.html` to the output folder. It shows the same curve with a slider. A copy for the built-in example is in [docs/gatecurve-demo.html](docs/gatecurve-demo.html).

![The report for the built-in example: pipeline duration against the remaining share of the target jobs' time, with the critical path at the selected speedup.](docs/gatecurve-report.png)

## From a timing spreadsheet

Use a UTF-8 CSV with `id,duration_s,needs,target` headers. Header names are case-insensitive, and extra named columns are allowed. Separate dependencies with semicolons and leave `needs` empty for jobs without dependencies. Use `true` or `false` (or `1` or `0`) in `target`. Durations must be exact to the millisecond. Quote grouped durations such as `"1,204.5"`.

Copy [release-workflow.csv](examples/release-workflow.csv) into your working directory.

```sh
gatecurve analyze release-workflow.csv --format markdown --output-dir out
```

```text
Pipeline time now: 1,415.5 s. Limited by: `checkout` > `build-linux` > `integration` > `publish`

Target jobs: `build-linux`

| Speedup of target jobs | Pipeline time | Then limited by |
| --- | --- | --- |
| 3x | 612.5 s | `checkout` > `security-scan` > `publish` |

Beyond that the target jobs no longer matter: the pipeline stays at 612.5 s.
```

Paste the Markdown from standard output into a pull request or ticket. The HTML report is saved to `out/report.html`.

## From a GitHub Actions run

`gatecurve capture-actions-plan OWNER/REPO RUN_ID ATTEMPT` reads the job timings of a public run and drafts the dependency list from the workflow file. You check the draft, mark the target jobs, and import it. The steps are in [docs/actions.md](docs/actions.md).

[examples/real-actions](examples/real-actions/README.md) does this for one CI run of the Black formatter. There the slowest chain goes through the Windows ARM test job. Speeding that job up by more than 1.54 times stops helping, because the ordinary Windows test job then sets the finish time; the pipeline goes from 291 to 193 seconds.

## What it assumes

- Job durations are fixed numbers. Real runs vary, so use typical values.
- Every job starts as soon as its dependencies finish. Waiting for a free runner is not modeled.
- All target jobs speed up by the same factor.

## Other commands

`gatecurve verify --output-dir out` rechecks a saved result against its input. Each run also writes `certificate.json`, which lists the segments of the curve as exact fractions. The calculation is described in [docs/method.md](docs/method.md).

## Tests

```sh
pip install '.[test]'
pytest -q
```

MIT license.

Developed with AI coding assistants under the author's direction.
