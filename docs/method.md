# Method and certificate

## Model

Every node in the directed acyclic graph is a job with a baseline integer duration. The workflow has finish-to-start dependencies and unlimited capacity. At a retained fraction $x$ between zero and one, a targeted job takes $x$ times its baseline duration. Other jobs retain their baseline duration. The modeled finish time is the longest source-to-sink path length.

Let a path have unscaled duration $a$ and targeted baseline duration $b$. Its duration is $a + bx$. The makespan is the maximum over all path lines, so it is convex, piecewise linear and nondecreasing in $x$.

## Find all intervals

At any rational $x = u/v$, a topological pass maximizes path sums with integer scores $av + bu$. The pass saves a predecessor for each job so it can reconstruct one optimal path. To pick a path just inside the domain at either endpoint, the oracle breaks ties toward higher slope at zero and lower slope at one. Canonical topological order resolves any remaining ties.

Suppose lines $L$ and $R$ are known to be optimal at the endpoints of an interval. Identical lines are optimal across it, since affine paths bounded above by the same line at the endpoints are bounded above everywhere between. If the lines differ, their crossing lies in the interval. Evaluate the exact optimum there.

- If the two lines attain the optimum at the crossing, apply the same endpoint argument to each half. The crossing is a breakpoint when both adjacent intervals have positive width.
- If the optimum is above the two lines, its witness becomes the inner endpoint for two smaller searches.

Zero-width intervals are discarded and consecutive equal lines are coalesced. The search uses a stack, so graph depth and breakpoint depth do not consume the Python recursion limit. Every scalar oracle call takes one topological pass and one witness trace. Runtime is output-sensitive in the number of regimes found. A dependency graph can encode exponentially many paths, and the method does not list the paths to solve it. The number of distinct affine regimes still determines the work and the amount of witness data returned.

For a broader treatment of parametric critical paths, see [van Pinxten et al., IEEE TCAD](https://doi.org/10.1109/TCAD.2018.2857360).

## Certificate version 1

`certificate.json` has three top-level fields.

| Field | Meaning |
| --- | --- |
| `schema_version` | Integer `1`. |
| `workflow_sha256` | SHA-256 digest of normalized workflow JSON. Job IDs and each dependency list are sorted, defaults are filled in, JSON object keys are sorted, and separators are compact. |
| `segments` | Intervals from retained fraction `0` to `1`, with no holes. Each has canonical rational strings `lo` and `hi`, integer `fixed_ms` and `targeted_ms`, and a source-to-sink array of job IDs `path`. |

The verifier checks the digest, coverage, increasing slopes, and the declared path's actual dependencies and duration coefficients. A separate scalar topological recurrence checks the path's optimality at both endpoints. Every admissible path has an affine duration, so the difference between any other path and the witness stays nonpositive throughout the interval. This verifies the envelope without running the intersection search. The hash ties the result to the exact normalized input and does not attest to where the data came from.

## Input details

Job IDs are case-sensitive and match `[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}`. Durations range from 0 to 1,000,000,000,000 ms. Zero-duration jobs remain part of the graph. Disconnected components are allowed. Workflow completion is the maximum of all sink finish times. With `analyze --finish-at JOB`, the report and saved calculation cover only that job and its transitive prerequisites.

The Actions importer expects each archived job to include positive integer `id` and `run_id`, exact display `name`, `status`, `conclusion`, and `started_at` and `completed_at` with timezones. Archive timestamp differences must be whole milliseconds. The imported graph uses the dependency plan you supply. Expand matrix jobs to their distinct display names and declare the actual job-to-job dependencies.

## Verify a report

Add `--details` to `analyze` or `demo` for exact switch ratios and a saved certificate.

Use the [JSON example](../README.md#analyze-a-workflow) as input.

```sh
gatecurve analyze workflow.json --output-dir out --details
```

```text
Modeled pipeline time: 450 s. Limited by: build > test > deploy
Open report: out/report.html

Target jobs: build

With unlimited speedup the pipeline approaches 150 s.

Saved workflow: out/.gatecurve-generations/11e0bdd2dabcac0fc5fcd78f12c728f2fb7e1917583869dc2896367ec8020cc6/workflow.json
Saved certificate: out/.gatecurve-generations/11e0bdd2dabcac0fc5fcd78f12c728f2fb7e1917583869dc2896367ec8020cc6/certificate.json
```

Then check the saved calculation and report.

```sh
gatecurve verify --output-dir out --check-report
```

```text
Verified 1 speedup range for the declared workflow.
Within each range, the same chain of jobs determines when the workflow finishes.
Verified the report at out/report.html.
```

Verification checks the declared job graph. With `--check-report` it also checks `out/report.html` against the last result saved with `--details`. Verification exits with status `2` if a saved result is missing or the requested check fails. See [the calculation and saved files](#read-a-published-snapshot).

## Read a published snapshot

`demo` and `analyze` write `report.html` by default. Add `--details` to save the normalized workflow,
certificate, and an archived copy of the report. `verify --output-dir` uses the latest calculation
saved with `--details` or a snapshot from an earlier Gatecurve version.

```sh
gatecurve demo --details
gatecurve verify --output-dir build/demo --check-report
```

`--check-report` checks the archived files against their digest, then compares `report.html` with
the archived report. A plain run can replace `report.html` while the previous saved calculation
remains available. Run again with `--details` to verify the newer calculation and its report.
The certificate covers the declared workflow graph. The GitHub job names and observed span come
from the provenance file generated by the importer. A `--finish-at` report keeps the names and
omits the full-run observed span.

Each distinct archived result occupies a directory under `.gatecurve-generations/`. Identical
results reuse that directory. Archived writers sharing an output directory are serialized and
replace `current.json` after updating the top-level report. Use distinct output directories for
concurrent analyses if you need to keep each top-level report. Use a separate directory for an
`import-actions --output-dir` snapshot. Both versions of `current.json` remain readable.

To reclaim space, pause publication and wait for readers. Keep the directory listed in
`current.json` and any historical results you still use. Other generation directories can be removed.

## Reproducible scale checks

Run from the repository root.

```sh
python -m scripts.benchmark
```

The script measures graph construction and validation, the sweep, certificate verification, and
HTML rendering separately. It also prints the current generated HTML size in bytes for each
workload. Tests check the first two workloads' stated graph sizes, witness sizes, and exact
intervals. The third combines a near-capacity graph with many long witnesses.

| Workload | Jobs | Dependencies | Regimes | Longest witness | Construct | Sweep | Verify | Render | Python peak |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Near edge cap | 10,000 | 199,790 | 1 | 10,000 | 0.244 s | 0.187 s | 0.044 s | 0.046 s | 23.72 MiB |
| Long witnesses, many regimes | 448 | 447 | 96 | 258 | 0.003 s | 0.140 s | 0.068 s | 0.005 s | 0.98 MiB |
| Large graph, many regimes | 9,048 | 9,047 | 24 | 9,002 | 0.067 s | 0.638 s | 0.345 s | 0.039 s | 12.00 MiB |

A local run on Apple arm64 with CPython 3.9.6 supplied these measurements. Timings and peak
allocations vary by run. All timings include allocation tracing. The peak covers traced Python
allocations from construction through rendering.
A common path prefix and the distinct suffixes are stored together once in the HTML. Short
paths can be read as text. Longer paths start as summaries and expand on demand in the witness
panel. At an exact switch the report shows both adjacent witnesses, with separate controls to expand
long paths. Slider movements reuse existing rows while the witness stays the same. The manually
triggered CI workflow exercises these reports in the browser. Regime count varies independently of
the graph validation caps.

To measure end-to-end time and HTML size for a default CLI run, use the denser 24-regime workload
with 9,048 jobs and 179,838 edges. The measurement includes process startup, JSON loading,
validation, solving, checking the result, rendering, and writing the report.

```sh
python -m scripts.benchmark --cli-scale build/scale
```
