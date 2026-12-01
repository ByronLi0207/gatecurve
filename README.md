# Gatecurve

**Find the exact point where speeding up CI moves the bottleneck to a different job path.**

![Gatecurve report for the synthetic release pipeline. A 2x speedup of three targeted jobs reduces the modeled duration from 350 s to 228 s. The curve changes critical path three times and levels off at 200 s.](docs/gatecurve-report.png)

In the bundled release pipeline, doubling the speed of three jobs saves **122 seconds**. Beyond **5×**, speeding them up further saves nothing because the security scan sets the finish time. Gatecurve calculates every switch between these regimes, shows which jobs set the finish time, and exports a certificate you can check separately.

On a public Black CI run, the model found that a 278-second Windows ARM test stops setting the finish time at about **1.54×**. At that point the Windows x64 test becomes a bottleneck and the modeled pipeline reaches **193 seconds**. [Replay Black's CI run](#replay-blacks-ci-run)

## Run the demo

From a checkout with Python 3.9 or newer:

```sh
python -m gatecurve demo
```

Open `build/demo/report.html`. The report opens at **2×**. Move the slider or click an exact fraction to inspect the critical path at that point. The same command writes `workflow.json` and `certificate.json`. The nine jobs and their timings are synthetic. The screenshot above was captured from the generated report.

```text
Modeled baseline 350 s  |  Zero-time limit 200 s
4 path segments  |  3 interior switches
Report       build/demo/report.html
Certificate  build/demo/certificate.json
Current      build/demo/current.json
```

Verify the bundled demo certificate and run the tests from the checkout.

```sh
python -m gatecurve verify build/demo/workflow.json build/demo/certificate.json
```

For the test suite, install the test extra in a virtual environment and run `python -m pytest -q`. [Test setup](CONTRIBUTING.md)

## Install

The CLI uses the Python standard library at runtime. From a checkout:

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install .
gatecurve --help
```

The commands also work as `python -m gatecurve`. The demo and the generated report work offline. The report is one HTML file with no remote assets.

## Analyze your own pipeline

Create a JSON file with each job's baseline duration in whole milliseconds, its direct prerequisites, and whether it should be accelerated.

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
gatecurve verify workflow.json build/report/certificate.json
```

Omitted `needs` and `target` default to `[]` and `false`. The positive-width regimes cover exactly `[0, 1]` in retained duration. Here `1` keeps the original timing, `1/2` doubles speed, and `0` models the zero-time limit. Each region reports a witness job path, its unscaled and targeted durations, and exact rational interval bounds. At a switch the adjacent witnesses tie. A shared output directory also has a `current.json` pointer. Read it once to use the report, workflow, and certificate from one snapshot while another run writes to the directory. [Read a published snapshot](docs/method.md#read-a-published-snapshot)

### Replay Black's CI run

This example uses public GitHub Actions timing facts from one successful run of Black. Its expanded dependency plan links the 23 test matrix jobs to coverage. Four other jobs finish independently. [Recorded timing facts, plan, and sources](examples/real-actions/README.md)

```sh
python -m gatecurve import-actions examples/real-actions/plan.json examples/real-actions/capture.json \
  --output build/black-workflow.json
python -m gatecurve analyze build/black-workflow.json --output-dir build/black \
  --title "Black CI on Windows ARM"
python -m gatecurve verify build/black-workflow.json build/black/certificate.json
```

| Reading | Duration |
| --- | ---: |
| Observed first job start to last job completion | 295 s |
| Modeled baseline in the declared dependency graph | 291 s |
| Modeled duration at and beyond a 139/90× speedup of Windows ARM Python 3.11 | 193 s |

The model suggests capping work on that one matrix job once it saves 98 seconds. Any further reduction in the modeled pipeline would also require work on another job. The archive records one run, and these savings come from a timing intervention in the model. [Standalone Black report](examples/real-actions/report.html)

### Build the offline report archive

From the checkout, generate a ZIP containing the synthetic demo and Black reports, their normalized workflows, and their verified certificates.

```sh
python -m scripts.build_release_asset
```

Extract `build/release/gatecurve-offline-reports.zip` and open `black/report.html` or `demo/report.html` in a browser. Both reports work offline.

### Use your own archived Actions timings

Supply a JSON plan that maps exact Actions display names to job IDs and dependencies. Archive one run attempt and include all its response pages. An optional capture envelope records the run and attempt IDs for consistency checks against available row metadata. Gatecurve checks job counts, unique identities and that declared prerequisites finish before their dependents start. Job durations use runner start and completion times. [Capture and matrix mapping](docs/actions.md)

## How it works

A dependency path has duration `fixed_ms + x × targeted_ms` at retained fraction `x`. The makespan is the maximum of these affine functions. Gatecurve uses an exact longest-path query where two candidate lines intersect. Each query either proves an interval boundary or exposes a path that dominates there. The verifier recomputes the longest duration at both endpoints of every interval and checks the witness path and coefficients. Equality at both endpoints proves equality throughout the interval. [Method, proof, and certificate format](docs/method.md)

The tests reproduce the published **32-unit** CPM example from Carnegie Mellon's *Project Management for Construction* and compare the sweep with exhaustive path enumeration on small DAGs. [Published example, Table 10-4](https://www.cmu.edu/cee/projects/PMbook/10_Fundamental_Scheduling_Procedures.html)

| Related tool | What it covers | Gatecurve's focus |
| --- | --- | --- |
| NinjaScope | Observed Ninja build traces and core-count simulation. | Exact timing interventions on a declared workflow graph. [NinjaScope](https://github.com/Orphis/ninjascope) |
| CI-esta | Observed and execution-only critical paths for GitHub Actions runs. | A continuous sweep of a proposed speedup, with independently checked witnesses. [CI-esta](https://ci-esta.readthedocs.io/en/latest/docs/critical-path/) |
| critpath | Observed GitHub Actions timing, queue waits, and blocking chains. | Offline inputs and exact breakpoints for targeted job durations. [critpath](https://github.com/vineetdev02/critpath) |

## Limits

- Durations are deterministic and remain fixed except for the common multiplier on targeted jobs. The model starts each job as soon as its prerequisites finish and assumes unlimited runners. Treat modeled savings as conditional on these assumptions.
- Dependencies and matrix expansions must be declared in the input. Gatecurve does not parse workflow YAML or model queueing, concurrency limits, approvals, retries, or cache variability.
- Validation accepts 1–10,000 jobs and up to 200,000 edges. Runtime and report size grow with the number of distinct regimes and witness lengths. The plot projects exact coordinates onto screen pixels. The table preserves exact interval bounds and coefficients.
- Each interval gets one witness. Multiple paths can tie on an interval or at an isolated point.

## Citation

Use [CITATION.cff](CITATION.cff) for the software citation. The project is licensed under the [MIT License](LICENSE).

## Development note

This project was developed with AI coding assistants under the author's direction; the author reviewed the code, tests and documentation.
