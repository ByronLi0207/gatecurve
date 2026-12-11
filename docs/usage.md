# Use gatecurve

See the [README](../README.md) for installation and a first JSON example.

For public runs, see [GitHub Actions capture and import](actions.md) and [GitLab stage-based import](case-postorius-gitlab.md). For certificates and scale checks, see [report verification](method.md).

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

For a UTF-8 spreadsheet export with semicolon-separated fields and decimal commas, use `--decimal-comma-csv`. A period groups thousands in this mode (`1.250,5` is 1,250.5 seconds). Quote dependency cells that contain semicolons, such as `"compile;audit"`.

```sh
cat > timings.csv <<'CSV'
id;duration_s;needs;target
compile;1.250,5;;true
audit;800,125;;false
sign;15,25;"compile;audit";false
CSV
gatecurve analyze timings.csv --decimal-comma-csv --finish-at sign --speedup 2 --format markdown
```

```text
At 2x speedup: 815.375 s to `sign`, saving 450.375 s. Limited by: `audit` > `sign`
```

Use the optional `queue_s` column (or `Wait Time (s)`) to record how long each job waits after its prerequisites finish. A blank means zero. JSON uses `queue_ms`. The same wait applies at every speedup.

```sh
cat > wait.csv <<'CSV'
id,duration_s,needs,target,Wait Time (s)
build,10,,FALSE,1.25
test,8,build,TRUE,3.5
CSV
gatecurve analyze wait.csv --speedup 2 --output-dir wait-report
```

```text
Queue time column: 'Wait Time (s)'.
At 2x speedup: 18.75 s, saving 4 s. Limited by: build > test
Modeled pipeline time: 22.75 s. Limited by: build > test
Open report: wait-report/report.html

Target jobs: test
```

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

Use your own CSV and dependency JSON from any directory. Run the example below from the checkout root. The [sample job export](../examples/weekly-ci-jobs.csv) and [dependency map](../examples/weekly-release-needs.json) are synthetic. The export has 132 job rows from 12 successful attempts of the same workflow.

```sh
gatecurve compare-runs examples/weekly-ci-jobs.csv \
  --needs examples/weekly-release-needs.json --finish-at release-gate \
  --scenario Cache 1.5 image-amd64 \
  --scenario Shards 1.25 integration-01 integration-02 integration-03 integration-04 \
  --cache-job image-amd64 --output weekly.csv --format markdown
```

The command writes one CSV row per run ID and attempt. It includes the gate, UTC timestamps, and times and savings in seconds. The four scenario columns in `weekly.csv` are `Scenario Cache gate time (s)`, `Scenario Cache saving (s)`, `Scenario Shards gate time (s)`, and `Scenario Shards saving (s)`. The name in each header comes from its `--scenario` flag. The Markdown lists each scenario's name, speedup, and target jobs. It names the cache job above the cache table. Optional CSV columns appear when they have values. The file uses UTF-8 with a byte order mark for Excel. If IDs have leading zeros or more than 15 digits, import the ID column as text to preserve all digits in Excel.

Append `> weekly.md` to save the Markdown for a ticket. The CSV location still goes to standard error. Without `--format markdown`, the terminal prints the conclusion, `Saved run comparison: weekly.csv`, and the sample range.

With 12 attempts, the reported P90 is the second-slowest time, so the drop describes this sample and can change substantially with a few different runs.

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
| `started_at_utc`, `completed_at_utc` | Prefer ISO timestamps like `2026-12-01T14:30:00Z`. Times without an offset are UTC. By default, slash dates with the year last are read month first, with a warning if both orders are possible. |
| `wall_seconds` | Recorded runtime in seconds, exact to the millisecond. `Wall Time (s)` works when `wall_seconds` is absent. Use a decimal point and quote grouped numbers such as `"1,250"`. Restore missing runtimes or omit the whole attempt. |
| `cache_hit`, `workflow_name`, `conclusion` | Optional. With `--cache-job`, include `cache_hit` and enter `true`, `false`, or a blank for that job. If you include `conclusion`, use `success` for every row. |
| `run_url` | Optional. Use the link to the exact run attempt. Leave this field blank on jobs without a link. Conflicting links leave the attempt without a URL. |

Header case and spaces can vary. Extra named columns, blank lines, and entirely empty trailing columns are allowed.

For a day-first spreadsheet export, add `--day-first` to read year-last slash dates as day/month/year in both timestamp columns. Use a single order for all year-last slash dates in the file. ISO and year-first dates still work.

```sh
cat > overnight.csv <<'CSV'
run_id,run_attempt,job_name,started_at_utc,completed_at_utc,wall_seconds
123,1,dispatch,11/12/2026 23:59:50,12/12/2026 00:00:30,40
CSV
echo '{"dispatch": []}' > overnight-needs.json
gatecurve compare-runs overnight.csv --day-first \
  --needs overnight-needs.json --finish-at dispatch \
  --scenario Cache 2 dispatch --scenario Tune 1.25 dispatch \
  --output overnight-result.csv --format markdown
```

```text
Compared 1 attempt from 2026-12-11T23:59:50Z to 2026-12-12T00:00:30Z.
| Observed gate time | 40 | 40 |  |  |  |
```

For example, a mobile release review row with `wall_seconds` of `228` and `Wall Time (s)` of `253` models Android compilation at 228 seconds.

For an export with no runtime column, use `--runtime-from-timestamps` when the job start and completion measure runtime in whole milliseconds. A runtime column still takes priority with this option.

Run this from the checkout root to try a timestamp-only version of the sample export.

```sh
python - <<'PY'
import csv

with open("examples/weekly-ci-jobs.csv", encoding="utf-8-sig", newline="") as source:
    with open("timestamps.csv", "w", encoding="utf-8", newline="") as output:
        reader = csv.DictReader(source)
        columns = [name for name in reader.fieldnames if name != "wall_seconds"]
        writer = csv.DictWriter(output, columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(reader)
PY
gatecurve compare-runs timestamps.csv --runtime-from-timestamps \
  --needs examples/weekly-release-needs.json --finish-at release-gate \
  --scenario Cache 1.5 image-amd64 \
  --scenario Shards 1.25 integration-01 integration-02 integration-03 integration-04 \
  --cache-job image-amd64 --output weekly.csv --format markdown
```

```text
Lower modeled P90 for release-gate: Cache at 947 s (down 360 s from 1,307 s).
```

List each job in the JSON map with an array of its prerequisite names. Use `[]` for a job with no prerequisites. Both scenarios use this same map. Each `--scenario` takes a name, a speedup of at least 1, and one or more job names. Quote names with spaces.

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

An Actions matrix with `captions: [on, off]` and job name `Playback ${{ matrix.captions }}` keeps the unquoted labels as text and matches the archived jobs `Playback on` and `Playback off`. Run the following with the paths to your own archived playback attempts and their original workflow.

```sh
gatecurve prepare-runs inputs/playback-week.jsonl --workflow inputs/playback.yml --output-dir after
```

```text
Prepared 48 job rows from 12 run attempts. Review the draft dependencies before comparing runs.
```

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

The prepared dependency file carries fixed `strategy.max-parallel` limits and the job names that share each limit. Gatecurve reads positive integers such as `2`, quoted decimal integers such as `'2'`, and expressions of the form `${{ fromJSON('2') }}`. The Markdown lists the limits used in the model. For other expressions, supply the actual limits to `compare-runs` using one `--max-parallel N JOB [JOB ...]` per group. Explicit groups replace all limits from the prepared file. Include every job that shares those slots, even if the gate does not depend on it. A job can belong to one group.

The recorded timestamps set priority among ready jobs. The model leaves out runner shortages, queues shared with other attempts, and setup delays beyond the job durations. With a dependency file that has no limits and no explicit groups, this example gives Cache a modeled P90 of 246.667 s against an unlimited baseline of 344 s.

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

### Save a run list and every attempt with gh

For an optional download, use authenticated `gh` and `jq` in a fresh directory. Set the repository, workflow file, and inclusive UTC dates.

```sh
(
  set -eu
  repo=OWNER/REPO
  workflow=release.yml
  from_date=2026-11-01
  through_date=2026-11-30

  gh run list --repo "$repo" --all --workflow "$workflow" \
    --created "$from_date..$through_date" --limit 1000 \
    --json databaseId,attempt,headSha,workflowDatabaseId,createdAt,status,conclusion,url \
    --jq '.[]' > list.jsonl
  if [ "$(wc -l < list.jsonl)" -ge 1000 ]; then
    printf '%s\n' 'List reached 1,000 runs. Use shorter date windows.' >&2
    exit 1
  fi

  runs=$(jq -r '[.databaseId, .attempt] | join(" ")' list.jsonl)
  : > details.jsonl
  failed=0
  while IFS=' ' read -r run latest; do
    [ -n "$run" ] || continue
    n=1
    while [ "$n" -le "$latest" ]; do
      if detail=$(gh run view "$run" --repo "$repo" --attempt "$n" \
        --json databaseId,attempt,headSha,workflowDatabaseId,status,conclusion,url,jobs --jq .) \
        && [ -n "$detail" ]; then
        printf '%s\n' "$detail" >> details.jsonl
      else
        printf 'Could not export run %s, attempt %s.\n' "$run" "$n" >&2
        failed=1
      fi
      n=$((n + 1))
    done
  done <<EOF
$runs
EOF
  [ "$failed" -eq 0 ]
)
```

The loop keeps the attempts it could download and reports each fetch failure with its run ID and attempt number. Any fetch failure gives the loop a nonzero exit status. A failed workflow attempt still belongs in the export. `collect-runs` reports which attempts it leaves out. If you split a window, use separate directories and combine the matching lists and details from non-overlapping windows. See the [GitHub CLI run list](https://cli.github.com/manual/gh_run_list) and [run view](https://cli.github.com/manual/gh_run_view) commands.

## Compare a month across commits

Use saved successful, complete attempts such as the output of `collect-runs`. Keep the `collect-runs` summary for the selection window and exclusions. Remove cache rows for excluded attempts. If you have the original run list and attempt details, [make the full report in one command](#make-a-monthly-report-from-saved-exports).

Save the workflow that ran for each `headSha` at `revisions/<full-sha>/release.yml`. Commits share a group when their parsed workflow settings match. Comments, indentation, and equivalent YAML styles can share a group. Fixed matrix `max-parallel` values such as `2` and `'2'` share a group when they specify the same slot count and the other settings match. The order of lists and matrix axes is retained.

Gatecurve reads each workflow group's fixed matrix limits from its saved YAML. If a limit depends on values from the run, supply the actual limits using `--max-parallel N JOB [JOB ...]`. These options replace all saved limits in every workflow group. If the manual limits or the job names differ across revisions, split the saved attempts and compare each set separately.

The [saved attempts](../examples/monthly-handoff/runs.jsonl), workflow revisions, and [cache records](../examples/monthly-handoff/cache.csv) are synthetic. Two commits used the same two-slot workflow. A third used a four-slot workflow. Install the Actions extra as shown above and run from the checkout root.

```sh
gatecurve compare-monthly examples/monthly-handoff/runs.jsonl \
  --workflows examples/monthly-handoff/revisions --workflow-file release.yml \
  --finish-at "Promote production" \
  --scenario Cache 1.5 "Build container (amd64)" \
  --scenario Shards 1.25 "Integration (1/4)" "Integration (2/4)" "Integration (3/4)" "Integration (4/4)" \
  --cache examples/monthly-handoff/cache.csv --cache-job "Build container (amd64)" \
  --include-timestamps --output build/monthly-handoff/month.csv --format markdown
```

The Markdown starts with these lines.

```text
Lowest modeled P90 by workflow group for Promote production: Cache in 1, Shards in 1.

Compared 6 attempts across 3 commits and 2 workflow groups. Job times span 2026-11-03T14:30:00Z to 2026-11-28T14:35:31Z.
```

The four-slot group reports a Cache P90 of 230.333 seconds. The two-slot group reports a Shards P90 of 232 seconds. Each group shows its short commit SHAs, UTC job dates, observed and baseline P90, the P90 drop, and attempts with no saving. With `--cache`, it also shows the count and median savings for hits, misses, and unknowns. The file message is `Saved monthly comparison: build/monthly-handoff/month.csv`. It goes to standard error in Markdown mode. The default text summary prints the conclusion, then the file message.

Paste the grouped Markdown summary into a ticket and attach the CSV. The CSV keeps the original commit SHA, run ID, attempt and link for each row. Import long IDs as text in Excel to keep all digits.

Use `--include-timestamps` to chart attempts by date. It adds the UTC timestamp of the first job start and of the selected gate's finish to each CSV row. The first row of the example has these values:

```csv
First job start (UTC),Gate finish (UTC)
2026-11-03T14:30:00Z,2026-11-03T14:34:13Z
```

### Make a monthly report from saved exports

This synthetic release example has [60 runs](../examples/monthly-adoption/list.jsonl), [62 attempts with 616 job records](../examples/monthly-adoption/details.jsonl), three saved workflow revisions, and [BuildKit cache records](../examples/monthly-adoption/buildkit-cache.csv). Two runs succeeded on retry. Install the Actions extra as shown above and run from the checkout root.

```sh
gatecurve compare-monthly examples/monthly-adoption/list.jsonl \
  --attempt-details examples/monthly-adoption/details.jsonl \
  --repository demo-fixtures/payment-release --workflow 823101 \
  --from-date 2026-11-01 --through-date 2026-11-30 \
  --workflows examples/monthly-adoption/revisions --workflow-file release.yml \
  --finish-at 'Approve production rollout' \
  --scenario Cache 1.5 'Build OCI image [amd64]' \
  --scenario Shards 1.25 'Contract tests (1/4)' 'Contract tests (2/4)' 'Contract tests (3/4)' 'Contract tests (4/4)' \
  --cache examples/monthly-adoption/buildkit-cache.csv --cache-job 'Build OCI image [amd64]' \
  --output build/monthly-adoption/nov.csv --format markdown
```

The report starts with these lines.

```text
Lowest modeled P90 by workflow group for Approve production rollout: Cache in 1, Shards in 1.

Compared 60 attempts across 3 commits and 2 workflow groups. Job times span 2026-11-01T06:00:08Z to 2026-11-30T18:04:47Z.
```

The two-slot group spans Nov 1 through Nov 15 UTC. It pools 30 attempts from `c65175a9` and `f3101772`, and its Shards P90 is 253.2 seconds, down from 304. Here is the four-slot group's cache table. All savings are in seconds.

```text
| Cache hit | Attempts | Cache | Shards |
| --- | ---: | ---: | ---: |
| No | 10 | 86.833 | 0 |
| Yes | 10 | 27 | 0 |
| Unknown | 10 | 68.167 | 0 |
```

The four-slot group spans Nov 16 through Nov 30 UTC, with 30 attempts from `6b48b73f`. Cache lowers its modeled P90 from 312 to 223.667 seconds. The same Markdown names the two excluded attempts. The command writes one CSV at `build/monthly-adoption/nov.csv`.

For your own saved exports, replace the input paths, repository, workflow ID, and dates. The date window includes both endpoints and uses each run's creation date in UTC. Group dates cover the jobs from first start to gate finish. Include cache records for any exported attempts. Rows for known excluded attempts are skipped. Blank or missing records count as unknown.

If the workflow ran from each run's `headSha`, you can replace `--workflows ... --workflow-file release.yml` with `--git-worktree . --workflow-file .github/workflows/release.yml` from the source checkout. Gatecurve uses `git show` on the local history. Make sure the selected commits and workflow path exist there. To download source files before running the report, see the [optional `gh` commands](#save-a-run-list-and-every-attempt-with-gh).

## Replay archived CI runs

- [Reproduce the Black run offline](../examples/real-actions/README.md#reproduce-offline).
- [Analyze a pytest-bdd release](case-pytest-bdd.md#analyze-the-release).
- Another worked case: [analyze a GitLab pipeline for Postorius](case-postorius-gitlab.md#analyze-the-pipeline).
- A third worked case: [analyze a Woodpecker CI pipeline for Codeberg Pages](case-pages-server-woodpecker.md#analyze-the-pipeline).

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
