# Method and certificate

## Model

Every node in the directed acyclic graph is a job with a baseline integer duration. The workflow has finish-to-start dependencies and unlimited capacity. At a retained fraction $x$ between zero and one, a targeted job takes $x$ times its baseline duration. Other jobs retain their baseline duration. The modeled finish time is the longest source-to-sink path length.

Let a path have unscaled duration $a$ and targeted baseline duration $b$. Its duration is $a + bx$. The makespan is the maximum over all path lines, so it is convex, piecewise linear and nondecreasing in $x$.

## Find all intervals

At any rational $x = u/v$, a topological pass maximizes path sums with integer scores $av + bu$. The pass saves a predecessor for each job so it can reconstruct one optimal path. To pick a path just inside the domain at either endpoint, the search breaks ties toward higher slope at zero and lower slope at one. Canonical topological order resolves any remaining ties.

Suppose lines $L$ and $R$ are known to be optimal at the endpoints of an interval. Identical lines are optimal across it, since affine paths bounded above by the same line at the endpoints are bounded above everywhere between. If the lines differ, their crossing lies in the interval. Evaluate the exact optimum there.

- If the two lines attain the optimum at the crossing, apply the same endpoint argument to each half. The crossing is a breakpoint when both adjacent intervals have positive width.
- If the optimum is above the two lines, use the chain that produced it to continue the search on both sides of the crossing.

Gatecurve checks the jobs and dependencies at each speedup it tests. The work grows with the size of the workflow and the number of times a different job chain takes over. Gatecurve finds those changes without listing every possible chain.

For a broader treatment of parametric critical paths, see [van Pinxten et al., IEEE TCAD](https://doi.org/10.1109/TCAD.2018.2857360).

## Certificate version 1

`certificate.json` has three top-level fields.

| Field | Meaning |
| --- | --- |
| `schema_version` | Integer `1`. |
| `workflow_sha256` | SHA-256 digest of normalized workflow JSON. Job IDs and each dependency list are sorted, defaults are filled in, JSON object keys are sorted, and separators are compact. |
| `segments` | Intervals from retained fraction `0` to `1`, with no holes. Each has canonical rational strings `lo` and `hi`, integer `fixed_ms` and `targeted_ms`, and a source-to-sink array of job IDs `path`. |

The verifier checks the digest, coverage, increasing slopes, and the declared path's actual dependencies and duration coefficients. A separate scalar topological recurrence checks the path's optimality at both endpoints. Every admissible path has an affine duration, so the saved path stays at least as long as every other path throughout the interval. This verifies the whole interval without repeating the search. The hash ties the result to the exact normalized input and does not attest to where the data came from.

## Input details

Job IDs are case-sensitive and match `[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}`. Durations range from 0 to 1,000,000,000,000 ms. Zero-duration jobs remain part of the graph. Disconnected components are allowed. Workflow completion is the maximum of all sink finish times. With `analyze --finish-at JOB`, the report and saved calculation cover only that job and its transitive prerequisites.

The Actions importer expects each archived job to include positive integer `id` and `run_id`, exact display `name`, `status`, `conclusion`, and `started_at` and `completed_at` with timezones. Archive timestamp differences must be whole milliseconds. The imported graph uses the dependency plan you supply. Expand matrix jobs to their distinct display names and declare the actual job-to-job dependencies.

## Verify a report

Add `--details` to `analyze` or `demo` to save a certificate and print the exact speedups at which another job chain takes over.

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

To verify against an original timing CSV, pass the CSV and saved certificate as paths. Repeat the analysis options for the CSV format and for any gate whose job and prerequisites the certificate covers, as in this [decimal-comma example](usage.md#analyze-a-timing-spreadsheet).

```sh
gatecurve analyze timings.csv --decimal-comma-csv --finish-at sign --details --output-dir audit > analysis.txt
certificate=$(sed -n 's/^Saved certificate: //p' analysis.txt)
gatecurve verify timings.csv "$certificate" --decimal-comma-csv --finish-at sign
```

```text
Verified 2 speedup ranges for the declared workflow.
Within each range, the same chain of jobs determines when the workflow finishes.
```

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

Each run with `--details` saves its result in a folder under `.gatecurve-generations/`.
Identical results share a folder. If runs share an output folder, `report.html` shows the last
report written there. Use separate output folders for analyses whose reports you want to keep. Use a
different output folder for `import-actions --output-dir`.

To free space, pause writes and wait for anyone reading the saved files to finish. Then delete old
folders under `.gatecurve-generations/`. Keep the folder named in `current.json` and any older
results you still need.

Long job chains start collapsed in the report. Choose **Show full path** to see every job in the chain.

## For maintainers

### Reproducible scale checks

Run from the repository root.

```sh
python -m scripts.benchmark
```

The script measures graph construction and validation, the search for speedup ranges, certificate
verification, and HTML rendering separately. It also prints the HTML file size in bytes for each
workload. A regime is a speedup range where the same job chain sets the finish time. That chain is
the witness for the range. Tests check the first two workloads' graph sizes, witness lengths, and
exact ranges. The third combines a near-capacity graph with many long witnesses.

| Workload | Jobs | Dependencies | Regimes | Longest witness | Construct | Sweep | Verify | Render | Python peak |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Near edge cap | 10,000 | 199,790 | 1 | 10,000 | 0.244 s | 0.187 s | 0.044 s | 0.046 s | 23.72 MiB |
| Long witnesses, many regimes | 448 | 447 | 96 | 258 | 0.003 s | 0.140 s | 0.068 s | 0.005 s | 0.98 MiB |
| Large graph, many regimes | 9,048 | 9,047 | 24 | 9,002 | 0.067 s | 0.638 s | 0.345 s | 0.039 s | 12.00 MiB |

A local run on Apple arm64 with CPython 3.9.6 supplied these measurements. Timings and peak
allocations vary by run. All timings include allocation tracing. The peak covers traced Python
allocations from construction through rendering.

The HTML stores the shared start of the paths once and saves the rest of each path separately.
The report shows short paths in full. At an exact switch, it shows both tied paths and gives
each long path its own expand button. The slider reuses visible rows while the selected path stays
the same. The manually triggered CI workflow tests these reports in a browser. The number of
speedup ranges varies independently of the input size limits.

To measure end-to-end time and HTML size for a default CLI run, use the denser 24-regime workload
with 9,048 jobs and 179,838 edges. The measurement includes process startup, JSON loading,
validation, solving, checking the result, rendering, and writing the report.

```sh
python -m scripts.benchmark --cli-scale build/scale
```
