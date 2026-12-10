# gatecurve

For a CI pipeline, gatecurve answers: if these jobs got faster, how much sooner would the whole pipeline finish, and which jobs would hold it up next?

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

The output starts with these lines, followed by the saved file paths.

```text
Pipeline time now: 450 s. Limited by: build > test > deploy
Target jobs: build
With unlimited speedup the pipeline approaches 150 s.
```

Run the built-in example:

```sh
gatecurve demo
```

The summary starts like this:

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

Open `out/report.html` for your input or `build/demo/report.html` for the demo. Both show the curve with a slider. A copy of the demo is in [docs/gatecurve-demo.html](docs/gatecurve-demo.html).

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

Paste the Markdown from standard output into a pull request or ticket. It shows exact switch ratios. The HTML report is saved to `out/report.html`.

## From a GitHub Actions run

Install the Actions extra and try a public run:

```sh
pip install 'gatecurve[actions] @ git+https://github.com/ByronLi0207/gatecurve'
gatecurve capture-actions-plan psf/black 46072515738 1 --output-dir build/actions-capture
```

Replace the repository, run ID, and attempt number with the values from your run URL. Use a new output directory per run. Review the draft, mark the target jobs, and follow [the import steps](docs/actions.md).

[examples/real-actions](examples/real-actions/README.md) replays a Black formatter run. A speedup of about 1.54 for the Windows ARM test cuts the modeled time from 291 to 193 seconds. The ordinary Windows test then sets the finish time.

## What it assumes

- Job durations are fixed numbers. Real runs vary, so use typical values.
- Every job starts as soon as its dependencies finish. Waiting for a free runner is not modeled.
- All target jobs speed up by the same factor.
- Inputs can have 1 to 10,000 jobs, up to 200,000 dependencies, and up to 1,000,000,000,000 ms per job.

## Other commands

`gatecurve verify --output-dir out` rechecks a saved result against its input. Each run also writes `certificate.json`, which lists the segments of the curve as exact fractions. The calculation is described in [docs/method.md](docs/method.md).

## Tests

To run the tests, keep the virtual environment active and get a source checkout:

```sh
git clone https://github.com/ByronLi0207/gatecurve
cd gatecurve
pip install '.[test]'
python -m pytest -q
```

MIT license.

Developed with AI coding assistants under the author's direction.
