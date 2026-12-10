# gatecurve

Gatecurve helps people who maintain CI pipelines estimate how much sooner a run would finish if selected jobs got faster, and which jobs would hold it up next.

## Install

Use Python 3.9 or newer and Git. The base package has no runtime dependencies. On macOS or Linux, create and activate a virtual environment:

```sh
python3 -m venv .venv
. .venv/bin/activate
pip install git+https://github.com/ByronLi0207/gatecurve
```

## Use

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

```sh
gatecurve demo
```

```text
Modeled pipeline time: 350 s. Limited by: checkout > compile-native > integration > publish
Open report: build/demo/report.html

Target jobs: compile-native, unit-tests, docs-build

Speedup of target jobs  Pipeline time  Then limited by
1.43x                   260 s          checkout > unit-tests > coverage > publish
2.50x                   212 s          checkout > docs-build > link-check > publish
5x                      200 s          checkout > security-scan > publish

Beyond that the target jobs no longer matter: the pipeline stays at 200 s.
```

![The report for the built-in example: pipeline duration against the remaining share of the target jobs' time, with the critical path at the selected speedup.](docs/gatecurve-report.png)

## From a timing spreadsheet

Copy [release-workflow.csv](examples/release-workflow.csv) into your working directory. Use UTF-8, with `id,duration_s,needs,target` headers. Headers are case-insensitive and extra named columns are allowed. Separate dependencies with semicolons. Leave `needs` empty for independent jobs. Use `true` or `false` (or `1` or `0`) in `target`. Durations must be exact to the millisecond. Quote grouped durations such as `"1,204.5"`.

```sh
gatecurve analyze release-workflow.csv --format markdown --output-dir out
```

```text
Modeled pipeline time: 1,415.5 s. Limited by: `checkout` > `build-linux` > `integration` > `publish`

Target jobs: `build-linux`

| Speedup of target jobs | Pipeline time | Then limited by |
| --- | --- | --- |
| 3x | 612.5 s | `checkout` > `security-scan` > `publish` |

Beyond that the target jobs no longer matter: the pipeline stays at 612.5 s.
```

Paste the Markdown into a pull request or ticket. Switch ratios are rounded by default. Open `out/report.html` to explore the result.

## Estimate a speedup at a release gate

Use `--speedup X` with a decimal factor of at least 1 for all jobs marked as targets. Use `--finish-at JOB` with the exact job ID to model only that job and its prerequisites. Both options work with CSV and JSON. Add `--details` for switch points and a saved calculation.

Run from the cloned repository root with the [synthetic release workflow](examples/release-gate.csv).

```sh
gatecurve analyze examples/release-gate.csv --speedup 1.25 --finish-at release-gate --format markdown
```

```text
At 1.25x speedup: 1,247 s to `release-gate`, saving 155 s. Limited by: `checkout` > `compatibility-test` > `release-gate`

Modeled time to `release-gate`: 1,402 s. Limited by: `checkout` > `build-release` > `package-smoke` > `release-gate`

Target jobs: `build-release`
```

## From a GitHub Actions run

```sh
pip install 'gatecurve[actions] @ git+https://github.com/ByronLi0207/gatecurve'
gatecurve capture-actions-plan psf/black 46072515738 1 --output-dir build/actions-capture
```

Replace the repository, run ID, and attempt number with the values from your run URL. Use a new output directory per run. Capture uses public runs, and import requires every archived job to have completed successfully. Review the draft, mark the target jobs, and follow [the import steps](docs/actions.md).

[The Black example](examples/real-actions/README.md) shows a 291-second modeled baseline and a 295-second observed span. Making the Windows ARM test about 1.54 times faster cuts the modeled time to 193 seconds. The other Windows test then sets the finish time.

## What it assumes

- Job durations are fixed numbers. Real runs vary, so use typical values.
- Every job starts as soon as its dependencies finish. Waiting for a free runner is not modeled.
- All target jobs speed up by the same factor.
- Inputs can have 1 to 10,000 jobs, up to 200,000 dependencies, and up to 1,000,000,000,000 ms per job.

## Verify a report

Add `--details` to `analyze` or `demo` for exact switch ratios and a saved certificate.

```sh
gatecurve analyze workflow.json --output-dir out --details
gatecurve verify --output-dir out --check-report
```

```text
Verified 1 segment for the declared workflow.
Verified the report at out/report.html.
```

Verification checks the declared job graph. With `--check-report` it also checks `out/report.html` against the last result saved with `--details`. Verification exits with status `2` if a saved result is missing or the requested check fails. See [the calculation and saved files](docs/method.md).

## Tests

```sh
git clone https://github.com/ByronLi0207/gatecurve
cd gatecurve
pip install '.[test]'
python -m pytest -q
```

MIT license.

Developed with AI coding assistants under the author's direction.
