# Gatecurve

**Find the exact point where speeding up CI moves the bottleneck to a different job path.**
An exact switch marks the boundary between neighboring positive-width ranges where different critical paths determine completion in the declared dependency graph.

From a checkout with Python 3.9 or newer, generate the interactive report.

```sh
python -m gatecurve demo
```

Open `build/demo/report.html`. Choose **Baseline** for 350 seconds, **2×** for 228 seconds, or the **5×** entry in the exact switch menu for the 200-second floor. You can open the standalone HTML directly after downloading it, or extract the ZIP for both reports. [Download the demo HTML](docs/gatecurve-demo.html?raw=true) · [Download the offline reports ZIP](docs/gatecurve-offline-reports.zip?raw=true)

![Gatecurve report for the synthetic release pipeline. A 2x speedup of three targeted jobs reduces the modeled duration from 350 s to 228 s. The curve changes critical path three times and levels off at 200 s.](docs/gatecurve-report.png)

In the bundled synthetic pipeline, doubling the speed of three jobs saves **122 seconds**. Beyond **5×**, the security scan sets the finish time. On a public Black CI run, the modeled bottleneck moves from a 278-second Windows ARM test to the `windows-latest` test at about **1.54×**, with a modeled duration of **193 seconds**. [Replay Black's CI run](#replay-blacks-ci-run)

## Verify the demo

The command prints the report, workflow, and certificate paths from one pinned snapshot. Verify the current snapshot through `current.json`.

```sh
python -m gatecurve verify --output-dir build/demo --check-report
```

The verifier checks the saved certificate against the normalized workflow, including independent longest-path calculations at each interval endpoint. `--check-report` also checks the HTML bytes against the snapshot digest.

For the test suite, install the test extra in a virtual environment and run `python -m pytest -q`. [Test setup](CONTRIBUTING.md)

## Install

The base install and its demo, analysis, JSON import, and verification commands use the Python standard library. Public Actions capture and YAML-backed drafting use PyYAML through the optional `actions` extra. From a checkout:

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install .
gatecurve --help
```

The commands also work as `python -m gatecurve`. The demo and the generated report work offline. The report is one HTML file with no remote assets.

## Analyze your own pipeline

Save the following example as `workflow.json`. Each job specifies its baseline duration in whole milliseconds, its direct prerequisites, and whether it should be accelerated.

```json
{
  "jobs": [
    {"id": "build", "duration_ms": 180000, "target": true},
    {"id": "test", "duration_ms": 30000, "needs": ["build"]},
    {"id": "scan", "duration_ms": 150000},
    {"id": "release", "duration_ms": 10000, "needs": ["test", "scan"]}
  ]
}
```

```sh
gatecurve analyze workflow.json --output-dir build/report --title "Release pipeline"
gatecurve verify --output-dir build/report
```

Open `build/report/report.html` to see a **220 s** baseline, a **160 s** floor, and one exact switch at **1.5×** (`2/3` retained duration). At that switch, the `build` and `test` chain ties with `scan` before the final `release` job.

Omitted `needs` and `target` default to `[]` and `false`. The positive-width regimes cover exactly `[0, 1]` in retained duration. Here `1` keeps the original timing, `1/2` doubles speed, and `0` models the zero-time limit. Each region reports a witness job path, its unscaled and targeted durations, and exact rational interval bounds. At a switch the adjacent witnesses tie. A shared output directory also has a `current.json` pointer. Read it once to use the report, workflow, and certificate from one snapshot while another run writes to the directory. [Read a published snapshot](docs/method.md#read-a-published-snapshot)

### Replay Black's CI run

This example uses public GitHub Actions timing facts from one successful run of Black. Imports require successful jobs, unique display names, and a one-to-one match with the plan. Black's expanded plan links the 23 test matrix jobs to coverage. Four other jobs finish independently. [Recorded timing facts, plan, and sources](examples/real-actions/README.md)

```sh
import_dir=build/black-import
python -m gatecurve import-actions examples/real-actions/plan.json \
  examples/real-actions/capture.json --output-dir "$import_dir"
generation=$(python -c 'import json, sys; print(json.load(open(sys.argv[1]))["generation"])' "$import_dir/current.json")
python -m gatecurve analyze "$import_dir/$generation/workflow.json" --output-dir build/black \
  --provenance "$import_dir/$generation/provenance.json" --title "Black CI on Windows ARM"
python -m gatecurve verify --output-dir build/black --check-report
```

| Reading | Duration |
| --- | ---: |
| Observed first job start to last job completion | 295 s |
| Modeled baseline in the declared dependency graph | 291 s |
| Modeled duration at and beyond a 139/90× speedup of Windows ARM Python 3.11 | 193 s |

The model suggests capping work on that one matrix job once it saves 98 seconds. Any further reduction in the modeled pipeline would also require work on another job. In three comparable first attempts, the modeled floor started between about 1.27× and 1.54×. [Three-run comparison](examples/real-actions/comparison/README.md) · [Black HTML source to download and open locally](examples/real-actions/report.html?raw=true)

### Build the offline report archive

From the checkout, generate a ZIP containing both reports, their normalized workflows and verified certificates, and the Black capture, reviewed plan, timing sidecar, source digests, and pinned upstream workflow with its MIT license.

```sh
python -m scripts.build_release_asset
```

Extract `build/release/gatecurve-offline-reports.zip` and open `black/report.html` or `demo/report.html` in a browser. Both reports work offline.

### Use your own archived Actions timings

Capture one successful public attempt and draft a plan from the pinned workflow.

```sh
python -m pip install '.[actions]'
gatecurve capture-actions-plan psf/black 46072515738 1 --output-dir build/actions-capture
```

Check the suggested dependencies against the pinned workflow and select your targets. The importer requires `"schema_version": 1` and `"reviewed": true`. It publishes the normalized workflow and timing sidecar together when you pass `--output-dir`. You can also draft offline from an archive with `draft-actions-plan`. [Capture, matrix mapping, and verification](docs/actions.md)

## How it works

A dependency path has duration `fixed_ms + x × targeted_ms` at retained fraction `x`. The makespan is the maximum of these affine functions. Gatecurve uses an exact longest-path query where two candidate lines intersect. Each query either proves an interval boundary or exposes a path that dominates there. The verifier recomputes the longest duration at both endpoints of every interval and checks the witness path and coefficients. Equality at both endpoints proves equality throughout the interval. [Method, proof, and certificate format](docs/method.md)

The tests reproduce the published **32-unit** CPM example from Carnegie Mellon's *Project Management for Construction* and compare the sweep with exhaustive path enumeration on small DAGs. [Published example, Table 10-4](https://www.cmu.edu/cee/projects/PMbook/10_Fundamental_Scheduling_Procedures.html)

Scope comparison checked against the linked project documentation on 2026-12-01.

| Related tool | What it covers | Gatecurve's focus |
| --- | --- | --- |
| NinjaScope | Observed Ninja build traces and core-count simulation. | Exact timing interventions on a declared workflow graph. [NinjaScope](https://github.com/Orphis/ninjascope) |
| CI-esta | Observed and execution-only critical paths for GitHub Actions runs. | A continuous sweep of a proposed speedup, with independently checked witnesses. [CI-esta](https://ci-esta.readthedocs.io/en/latest/docs/critical-path/) |
| critpath | Observed GitHub Actions timing, queue waits, and blocking chains. | Offline inputs and exact breakpoints for targeted job durations. [critpath](https://github.com/vineetdev02/critpath) |

## Limits

- Durations are deterministic and remain fixed except for the common multiplier on targeted jobs. The model starts each job as soon as its prerequisites finish and assumes unlimited runners. Treat modeled savings as conditional on these assumptions.
- The model uses the declared dependencies. The Actions draft helper handles static matrices and literal dependencies. Queueing, concurrency limits, approvals, retries, and cache variability are outside the model.
- Validation accepts 1–10,000 jobs and up to 200,000 edges. Runtime and report size grow with the number of distinct regimes and witness lengths. The plot projects exact coordinates onto screen pixels. The table preserves exact interval bounds and coefficients.
- Each interval gets one witness. Multiple paths can tie on an interval or at an isolated point.

## Citation

Use [CITATION.cff](CITATION.cff) for the software citation. The project is licensed under the [MIT License](LICENSE).

## Development note

This project was developed with AI coding assistants under the author's direction; the author reviewed the code, tests and documentation.
