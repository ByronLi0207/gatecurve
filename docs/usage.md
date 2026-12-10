# Use gatecurve

See the [README](../README.md) for installation and a first JSON example.

## Try the built-in example

```sh
gatecurve demo
```

```text
Modeled pipeline time: 350 s. Limited by: checkout > compile-native > integration > publish
Open report: build/demo/report.html

Target jobs: compile-native, unit-tests, docs-build

Speedup of target jobs  Pipeline time  Then limited by
about 1.43x             260 s          checkout > unit-tests > coverage > publish
2.50x                   212 s          checkout > docs-build > link-check > publish
5x                      200 s          checkout > security-scan > publish

Beyond that the target jobs no longer matter: the pipeline stays at 200 s.
```

![The built-in example report at its 350-second baseline.](gatecurve-report.png)

## Analyze a timing spreadsheet

Copy [release-workflow.csv](../examples/release-workflow.csv) into your working directory. Use UTF-8, with `id,duration_s,needs,target` headers. Headers are case-insensitive and extra named columns are allowed. Separate dependencies with semicolons. Leave `needs` empty for independent jobs. Use `true` or `false` (or `1` or `0`) in `target`. Durations must be exact to the millisecond. Use commas to group thousands and a decimal point for fractions, and quote values with commas, such as `"1,250.5"`.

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

Paste the Markdown into a pull request or ticket. Switch ratios marked "about" are rounded. Open `out/report.html` to explore the result.

## Estimate a speedup at a release gate

Use `--speedup X` with a decimal or ratio of at least 1 for all jobs marked as targets. For an exact switch, copy the ratio without the trailing `x`. The HTML report opens at that factor. Use `--finish-at JOB` with the exact job ID to model only that job and its prerequisites. Both options work with CSV and JSON. Add `--details` for switch points and a saved calculation.

The [synthetic release workflow](../examples/release-gate.csv) is in the repository checkout. If you only installed the package, clone the repository first.

```sh
git clone https://github.com/ByronLi0207/gatecurve
cd gatecurve
```

Run from the checkout root.

```sh
gatecurve analyze examples/release-gate.csv --speedup 1.25 --finish-at release-gate --format markdown
```

```text
At 1.25x speedup: 1,247 s to `release-gate`, saving 155 s. Limited by: `checkout` > `compatibility-test` > `release-gate`

Modeled time to `release-gate`: 1,402 s. Limited by: `checkout` > `build-release` > `package-smoke` > `release-gate`

Target jobs: `build-release`
```

## Compare speedups across release runs

Run from the checkout root. The [sample job export](../examples/weekly-ci-jobs.csv) and [dependency map](../examples/weekly-release-needs.json) are synthetic. The export has 132 job rows from 12 successful attempts of the same workflow.

```sh
gatecurve compare-runs examples/weekly-ci-jobs.csv \
  --needs examples/weekly-release-needs.json --finish-at release-gate \
  --scenario Cache 1.5 image-amd64 \
  --scenario Shards 1.25 integration-01 integration-02 integration-03 integration-04 \
  --cache-job image-amd64 --output weekly.csv --format markdown
```

The command writes one CSV row per run ID and attempt. It includes the gate, UTC timestamps, scenario names, and times and savings in seconds. The Markdown lists the speedups and target jobs once. Optional CSV columns appear when they have values. The file uses UTF-8 with a byte order mark for Excel. If IDs have leading zeros or more than 15 digits, import the ID column as text to preserve all digits in Excel.

The Markdown goes to standard output for pasting into a ticket. The file location goes to standard error in Markdown mode. Without `--format markdown`, the terminal prints the conclusion, `Saved run comparison: weekly.csv`, and the sample range.

```markdown
Lower modeled P90 for release-gate: Cache at 947 s (down 360 s from 1,307 s).

Compared 12 attempts from 2026-11-30T16:15:07Z to 2026-12-06T04:39:46Z.

Observed gate time runs from the first job start to the gate finish. It includes intervening waits.
Modeled times use job durations and dependencies and assume no runner queue. All times and savings are in seconds. P50 is the median. P90 uses nearest rank.

- Cache at 1.5x: image-amd64.
- Shards at 1.25x: integration-01, integration-02, integration-03, integration-04.

| Gate time | P50 | P90 | Median saving per attempt | P90 drop | Attempts with no saving |
| --- | --- | --- | --- | --- | --- |
| Observed gate time | 439 | 1,367 |  |  |  |
| Modeled baseline | 403 | 1,307 |  |  |  |
| Cache | 403 | 947 | 28.667 | 360 | 4 |
| Shards | 403 | 1,267.6 | 27.7 | 39.4 | 4 |

Median saving per attempt by recorded cache hit for image-amd64.

| Cache hit | Attempts | Cache | Shards |
| --- | --- | --- | --- |
| No | 4 | 263 | 38.5 |
| Yes | 8 | 9 | 9 |
```

Use these columns in your job export.

| Column | What to enter |
| --- | --- |
| `run_id`, `run_attempt` | The positive integer identifiers from the export. Keep one row per job in each attempt. |
| `job_name` | The exact name used in the JSON map. Each attempt must contain every job in the map. |
| `started_at_utc`, `completed_at_utc` | ISO timestamps like `2026-12-01T14:30:00Z` or date and time like `12/01/2026 14:30:00` (month first). Times without an offset are UTC. |
| `wall_seconds` | Job runtime in seconds, exact to the millisecond. Use a decimal point and quote grouped numbers such as `"1,250"`. |
| `cache_hit`, `workflow_name`, `conclusion` | Optional. With `--cache-job`, include `cache_hit` and enter `true`, `false`, or a blank for that job. If you include `conclusion`, use `success` for every row. |
| `run_url` | Optional. Use the link to the exact run attempt. Leave this field blank on jobs without a link. Conflicting links leave the attempt without a URL. |

Header case and spaces can vary. Blank lines and extra columns such as `runner_label` and `queued_at_utc` are allowed. List each job in the JSON map with an array of its prerequisite names. Use `[]` for a job with no prerequisites. Both scenarios use this same map. Each `--scenario` takes a name, a speedup of at least 1, and one or more job names. Quote names with spaces.

The observed span excludes the wait before the first job starts. The model uses `wall_seconds` for the gate and its prerequisites. The median saving uses the differences within attempts. The P90 drop subtracts the scenario P90 from the baseline P90.

## Set up and run the tests

```sh
git clone https://github.com/ByronLi0207/gatecurve
cd gatecurve
pip install '.[test]'
python -m pytest -q
```
