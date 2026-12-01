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

Job IDs are case-sensitive and match `[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}`. Durations range from 0 to 1,000,000,000,000 ms. Zero-duration jobs remain part of the graph. Disconnected components are allowed. Workflow completion is the maximum of all sink finish times. Use a dedicated input graph if you want to model completion of just one downstream gate.

The Actions importer expects each archived job to include positive integer `id` and `run_id`, exact display `name`, `status`, `conclusion`, and `started_at` and `completed_at` with timezones. Archive timestamp differences must be whole milliseconds. The imported graph uses the dependency plan you supply. Expand matrix jobs to their distinct display names and declare the actual job-to-job dependencies.


## Read a published snapshot

Every successful `demo` or `analyze` prints the report, workflow, and certificate paths from its own
snapshot. For the latest publication, `verify --output-dir` reads `current.json` once and verifies the
workflow and certificate from its relative `generation` path.

```sh
python -m gatecurve verify --output-dir build/demo
```

Add `--check-report` to recalculate the selected generation digest over the workflow, certificate,
and HTML. This checks the HTML bytes against the published snapshot ID. The certificate covers the
workflow's modeled timings and witness paths. GitHub origin and observed timing labels come from
the capture and sidecar.

A writer installs the full snapshot before atomically replacing the pointer. A previously selected
snapshot stays available after another run publishes. Identical artifacts reuse the same generation.

Both commands refresh the top-level report and certificate. Only `demo` refreshes the top-level
`workflow.json`. After reusing an output directory with `analyze`, choose the printed snapshot paths
or use `--output-dir` to verify. Writers sharing an output directory are serialized. If replacing
top-level files fails, the writer attempts to restore each previous file and reports the backup
location if restoration also fails. Snapshot readers continue using the preceding generation until
the pointer changes.

## Reproducible scale checks

Run from the repository root.

```sh
python -m scripts.benchmark
```

The script measures graph construction and validation, the sweep, certificate verification, and
HTML rendering separately. Tests check the first two workloads' stated graph sizes, witness sizes,
and exact intervals. The third combines a near-capacity graph with many long witnesses.

| Workload | Jobs | Dependencies | Regimes | Longest witness | Construct | Sweep | Verify | Render | Python peak | HTML bytes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Near edge cap | 10,000 | 199,790 | 1 | 10,000 | 0.262 s | 0.191 s | 0.045 s | 0.045 s | 23.72 MiB | 501,123 |
| Long witnesses, many regimes | 448 | 447 | 96 | 258 | 0.003 s | 0.147 s | 0.068 s | 0.005 s | 0.97 MiB | 101,670 |
| Large graph, many regimes | 9,048 | 9,047 | 24 | 9,002 | 0.080 s | 0.698 s | 0.368 s | 0.042 s | 12.00 MiB | 561,262 |

One local run on Apple arm64 with CPython 3.9.6 supplied these measurements. All timings include
allocation tracing. The peak covers traced Python allocations from construction through rendering.
A common path prefix and the distinct suffixes are stored together once in the HTML. Short
paths can be read as text. Longer paths start as summaries and expand on demand in the active
witness panel. Slider movements reuse existing rows while the witness stays the same. The
browser job exercises the near-cap and 24-regime reports and uses the exact switch menu from
the keyboard on the 96-regime fixture. Regime count varies independently of the graph validation caps.

To measure end-to-end CLI time and output size, run the denser 24-regime workload with 9,048 jobs
and 179,838 edges. One run on the same system took 1.468 s and wrote a 4,729,485-byte certificate
and 15,509,920 bytes across the output directory's files. The CLI measurement includes process
startup, JSON loading, validation, solving, certificate verification, rendering, and publication.

```sh
python -m scripts.benchmark --cli-scale build/scale
```
