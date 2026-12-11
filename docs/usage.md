# Use gatecurve

See the [README](../README.md) for installation and a first JSON example.

For public runs, see [capture and import](actions.md). For certificates and scale checks, see [report verification](method.md).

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

Paste the Markdown into a pull request or ticket. A switch ratio is the speedup at which two job chains tie and a different chain starts to set the finish time. Ratios marked "about" are rounded. Add `--details` to print exact ratios. Open `out/report.html` to explore the result.

## Estimate a speedup at a release gate

Use `--speedup X` with a decimal or ratio of at least 1 for all jobs marked as targets. Add `--details` to save the calculation. To set `--speedup` to an exact switch, copy the ratio from the `--details` output without the trailing `x`. The HTML report opens at that factor. Use `--finish-at JOB` with the exact job ID to model only that job and its prerequisites. Both options work with CSV and JSON.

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

The command writes one CSV row per run ID and attempt. It includes the gate, UTC timestamps, and times and savings in seconds. The four scenario columns in `weekly.csv` are `Scenario Cache gate time (s)`, `Scenario Cache saving (s)`, `Scenario Shards gate time (s)`, and `Scenario Shards saving (s)`. The name in each header comes from its `--scenario` flag. The Markdown lists each scenario's name, speedup, and target jobs. It names the cache job above the cache table. Optional CSV columns appear when they have values. The file uses UTF-8 with a byte order mark for Excel. If IDs have leading zeros or more than 15 digits, import the ID column as text to preserve all digits in Excel.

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

## Prepare a monthly release export

From the checkout root, install YAML support with `python -m pip install '.[actions]'`. The [run export](../examples/monthly-release/runs.jsonl), [workflow](../examples/monthly-release/release.yml), and [cache records](../examples/monthly-release/cache.csv) are synthetic. They cover 72 jobs in six successful attempts, including two attempts with the same run ID.

```sh
gatecurve prepare-runs examples/monthly-release/runs.jsonl --workflow examples/monthly-release/release.yml --cache examples/monthly-release/cache.csv --output-dir build/monthly-release
```

```text
Prepared 72 job rows from 6 run attempts. Review the draft dependencies before comparing runs.
Saved jobs: build/monthly-release/jobs.csv
Saved draft dependencies: build/monthly-release/release-needs.json
Inputs: runs.jsonl, release.yml, cache.csv. Gatecurve 0.1.0. Timestamps are UTC. Durations are in seconds.
```

The CSV keeps the original run ID, attempt, job ID, and job name. A run link is kept for the exact attempt. Durations come from the start and finish timestamps. Open the UTF-8 CSV in Excel or pass it to `compare-runs`.

Check the draft JSON against the workflow from the commits that ran. It uses exact display names and expands literal matrices and `needs` lists. All attempts must have the full set of successful jobs from the same graph. For reusable workflows or expression-based names that cannot be matched, prepare the job CSV and dependency map as shown in the previous section. Rerunning the preparation command replaces both generated files.

```sh
gatecurve compare-runs build/monthly-release/jobs.csv \
  --needs build/monthly-release/release-needs.json --finish-at "Promote gate" \
  --scenario Cache 1.5 "Build image (amd64)" \
  --scenario Shards 1.25 "Integration (1/4)" "Integration (2/4)" "Integration (3/4)" "Integration (4/4)" \
  --cache-job "Build image (amd64)" --output build/monthly-release/month.csv --format markdown
```

```text
Lower modeled P90 for Promote gate: Cache at 529 s (down 134 s from 663 s).

Compared 6 attempts from 2026-11-09T08:04:12Z to 2026-12-08T17:41:56Z.
```

The Markdown summary includes both speedups and the cache groups. The CSV at `build/monthly-release/month.csv` uses the same Cache and Shards headers as `weekly.csv` and includes the link for each attempt.

For your own export, save one JSON object per line with `databaseId`, `attempt`, and `jobs`. The optional `url` field carries the run link. Each job needs its ID, name, conclusion, and timestamps as exported by the GitHub CLI. Blank lines are allowed. To save one attempt from the relevant GitHub checkout, replace the sample ID and attempt in `gh run view 123456789 --attempt 1 --json databaseId,attempt,jobs,url,conclusion --jq . >> runs.jsonl`. [GitHub CLI manual](https://cli.github.com/manual/gh_run_view)

The optional UTF-8 cache CSV uses `run_id,run_attempt,job_name,cache_hit`. Header case and spaces can vary. Use one row per job with `true`, `false`, `1`, `0`, or a blank for unknown. Omit `--cache` if you have no cache file. Use `--cache-job` in the comparison when the prepared CSV includes cache records.

## Compare release speedups with a matrix limit

This synthetic [November release export](../examples/limited-release/runs.jsonl) has 36 attempts and 360 jobs. Its [workflow](../examples/limited-release/release.yml) limits four integration shards to two at a time. The [cache CSV](../examples/limited-release/cache.csv) records 12 misses and 24 hits. Install the Actions extra as shown above, then run these commands from the clone.

```sh
gatecurve prepare-runs examples/limited-release/runs.jsonl \
  --workflow examples/limited-release/release.yml --cache examples/limited-release/cache.csv \
  --output-dir build/limited-release

gatecurve compare-runs build/limited-release/jobs.csv \
  --needs build/limited-release/release-needs.json --finish-at "Promote gate" \
  --max-parallel 2 "Integration (1/4)" "Integration (2/4)" "Integration (3/4)" "Integration (4/4)" \
  --scenario Cache 1.5 "Build image (amd64)" \
  --scenario Shards 1.25 "Integration (1/4)" "Integration (2/4)" "Integration (3/4)" "Integration (4/4)" \
  --cache-job "Build image (amd64)" --output build/limited-release/month.csv --format markdown
```

```markdown
Lower modeled P90 for Promote gate: Shards at 344 s (down 40 s from 384 s).

Compared 36 attempts from 2026-11-02T08:00:00Z to 2026-11-30T01:06:52Z.

Observed gate time runs from the first job start to the gate finish. It includes intervening waits.
Inputs: jobs.csv, release-needs.json. Gatecurve 0.1.0. All times are in seconds. P90 uses nearest rank.
Jobs start when dependencies and a slot in their own group are ready. Ready jobs in a group take slots by recorded start time, then by job name. Slots free at the same time are counted together. Jobs outside these groups have unlimited slots.

- At most 2 in parallel: Integration (1/4), Integration (2/4), Integration (3/4), Integration (4/4).

- Cache at 1.5x: Build image (amd64).
- Shards at 1.25x: Integration (1/4), Integration (2/4), Integration (3/4), Integration (4/4).

| Gate time | P90 | P90 drop |
| --- | --- | --- |
| Observed gate time | 406 |  |
| Modeled baseline | 384 |  |
| Cache | 384 | 0 |
| Shards | 344 | 40 |

Median saving per attempt by recorded cache hit for Build image (amd64).

| Cache hit | Attempts | Cache | Shards |
| --- | --- | --- | --- |
| No | 12 | 0 | 27 |
| Yes | 24 | 0 | 58.8 |
```

The file message is `Saved run comparison: build/limited-release/month.csv`. The Excel-ready CSV keeps the run ID, attempt, link when present, and both scenarios' times in seconds. `Lower gate time` compares the two scenarios for that attempt. The Markdown summary goes to standard output and the file message goes to standard error.

Use one `--max-parallel N JOB [JOB ...]` per limited matrix. Copy the cap from `strategy.max-parallel` in the workflow that ran. Include every member that shares its slots, including jobs the gate does not depend on. A job can belong to one group. The recorded timestamps set priority among ready jobs. The model leaves out runner shortages, queues shared with other attempts, and setup delays beyond the job durations. With the limit omitted, this example gives Cache a modeled P90 of 246.667 s against an unlimited baseline of 344 s.

## Group saved release attempts by commit

The synthetic [run list](../examples/release-attempts/list.jsonl) and [attempt details](../examples/release-attempts/details.jsonl) follow the GitHub CLI export fields. Collect a month from these saved files.

```sh
gatecurve collect-runs examples/release-attempts/list.jsonl examples/release-attempts/details.jsonl \
  --repository fixture/release --workflow 31001 \
  --from-date 2026-11-01 --through-date 2026-11-30 --output build/release-runs.jsonl
```

```text
Collected 2 attempts across 2 commits. Excluded 2 attempts.
Saved run export: build/release-runs.jsonl
Inputs: list.jsonl, details.jsonl. Gatecurve 0.1.0. fixture/release, workflow 31001. Run creation dates 2026-11-01 through 2026-11-30, inclusive in UTC.

Commit aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa: 1 attempt
Commit bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb: 1 attempt

Run 86001001, attempt 1: No saved job details. Export this exact attempt.
Run 86001003, attempt 1: Workflow conclusion is 'failure'. Use a successful attempt.
```

Use the numeric `workflowDatabaseId` from the list. Dates are inclusive and use the run's creation date in UTC. Each included row keeps `headSha`, the original run and attempt IDs, and the job details. The rows for each commit stay together. Use `--format markdown` to paste the exclusions into a ticket.

Choose a commit and its matching workflow YAML when preparing jobs. Check the draft dependency map against that revision.

```sh
gatecurve prepare-runs build/release-runs.jsonl \
  --head-sha aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa \
  --workflow examples/release-attempts/release.yml --output-dir build/release-attempts
```

With `--head-sha`, cache records for other commit groups in the collected JSONL are skipped. Remove cache records for attempts excluded from the JSONL first.

Optional download with an authenticated GitHub CLI. Replace `OWNER/REPO` and the workflow name, then save details for each `RUN_ID` and each attempt `N` from 1 through its listed `attempt`. Start with a new details file for each download. If the list reaches 1,000 rows, use shorter date windows and combine the lists.

```sh
gh run list --repo OWNER/REPO --all --workflow release.yml --created '2026-11-01..2026-11-30' \
  --limit 1000 --json databaseId,attempt,headSha,workflowDatabaseId,createdAt,status,conclusion,url \
  --jq '.[]' > list.jsonl
gh run view RUN_ID --repo OWNER/REPO --attempt N \
  --json databaseId,attempt,headSha,workflowDatabaseId,status,conclusion,url,jobs \
  --jq . >> details.jsonl
```

[GitHub CLI run list](https://cli.github.com/manual/gh_run_list) and [run view](https://cli.github.com/manual/gh_run_view) document the export fields.

## Replay archived CI runs

- [Reproduce the Black run offline](../examples/real-actions/README.md#reproduce-offline).
- [Analyze a pytest-bdd release](case-pytest-bdd.md#analyze-the-release).

## Input format

- Use workflow JSON with a `jobs` array or a UTF-8 timing CSV with `id,duration_s,needs,target` headers.
- Give each job a unique ID. Dependencies refer to job IDs and must form an acyclic graph.
- Use integer `duration_ms` in JSON and `duration_s` in CSV. Durations must be exact to the millisecond.
- Mark the jobs to speed up with `target`. In CSV, separate dependencies with semicolons.

## Model assumptions

- Job durations are fixed numbers. Real runs vary, so use typical values.
- Every job starts as soon as its dependencies finish. Waiting for a free runner is not modeled.
- All target jobs speed up by the same factor.
- Inputs can have 1 to 10,000 jobs, up to 200,000 dependencies, and up to 1,000,000,000,000 ms per job.

## Set up and run the tests

```sh
git clone https://github.com/ByronLi0207/gatecurve
cd gatecurve
pip install '.[test]'
python -m pytest -q
```
