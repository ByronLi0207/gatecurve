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

Every successful `demo` or `analyze` publishes a snapshot containing `workflow.json`, `certificate.json`,
and `report.html`. The output directory's `current.json` contains a schema version and a relative
`generation` path. A writer installs the full snapshot before atomically replacing this pointer.
Readers load it once and use that same directory for all three files. A previously selected snapshot
stays available after another run publishes. Identical artifacts reuse the same generation.

```sh
out=build/demo
snapshot=$(python -c 'import json, sys; print(json.load(open(sys.argv[1]))["generation"])' "$out/current.json")
python -m gatecurve verify "$out/$snapshot/workflow.json" "$out/$snapshot/certificate.json"
```

The top-level output files remain available for interactive use. Writers sharing an output directory
are serialized, and a failed replacement restores the preceding top-level files. Use the snapshot
path when scheduling reads alongside writes. Keep earlier snapshots for as long as readers need them.

## Reproducible scale checks

Run from the repository root.

```sh
python -m scripts.benchmark
```

The script uses generated inputs and prints sweep time, verification time, and standalone HTML size for two workloads. The first approaches the node and edge validation caps. The second shares a long prefix across many regimes so the report still contains a separate witness for each interval. Times exclude graph construction and HTML rendering and vary by machine.


| Workload | Jobs | Dependencies | Regimes | Longest witness | Sweep | Verify | HTML bytes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Near edge cap | 10,000 | 199,790 | 1 | 10,000 jobs | 0.063 s | 0.043 s | 1,274,062 |
| Long witnesses, many regimes | 448 | 447 | 96 | 258 jobs | 0.061 s | 0.039 s | 800,176 |

One local run on Apple arm64 with CPython 3.9.6 supplied the timings. The tests check the near-cap graph size and the 96 exact intervals at multiples of `1/96`, and verify both certificates. Regime count varies independently of the graph validation caps.
