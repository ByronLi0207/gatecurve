# Would faster Django tests speed up a GitLab pipeline?

A maintainer of Postorius, the web interface of the GNU Mailman mailing list
manager, sees each push wait about 11 minutes for CI. The four Django test jobs
are the slowest. How much would faster tests save?

This case uses GitLab pipeline 3181255976 on the `master` branch, run on
2026-12-10 and downloaded on 2026-12-11 from the public GitLab API. Postorius
is licensed under GPL-3.0. [Pipeline](https://gitlab.com/mailman/postorius/-/pipelines/3181255976) and [CI file at that commit](https://gitlab.com/mailman/postorius/-/blob/e8180ca27babe96953a6e273b23cc3167f5eb1a3/.gitlab-ci.yml)

GitLab runs stages in order. The `qa` job is the only job in the first stage.
Every other job is in the `test` stage and waits for `qa`.

## Prepare the input

[Install gatecurve](../README.md#install). Download every page of one pipeline's
[Jobs API](https://docs.gitlab.com/api/jobs/#list-all-jobs-by-pipeline) response
and combine the jobs into one JSON array. This run fits on one page.
`import-gitlab` orders stages by observed start and uses stage barriers for
dependencies. Use an explicit workflow for custom `needs`.

```sh
curl -fsS -o jobs.json "https://gitlab.com/api/v4/projects/mailman%2Fpostorius/pipelines/3181255976/jobs?per_page=100"
gatecurve import-gitlab jobs.json --output postorius.json \
  --target 'test-django52: [311]' --target 'test-django52: [312]' \
  --target 'test-django52: [313]' --target 'test-django52: [314]'
```

```text
Imported 8 GitLab jobs to postorius.json using stages quality-assurance > test.
Fields used: name, stage, started_at, finished_at, created_at.
```

The importer also accepts a CSV with `job`, `stage`, `started_at`, and
`finished_at`, plus `created_at` when available. If a `pipeline_id` column is
present, its nonempty IDs must agree. Pass exact export names to
`--target`. The workflow converts names such as `test-django52: [311]` into
job IDs such as `test-django52:311`.

For reporting CSVs, `Job Status` or `job_status` can supply `status`, and
`Pipeline ID` can supply `pipeline_id` when the corresponding exact header is
absent. Rows marked `manual` or `skipped` with both timestamps empty are left
out of the model. Their nonempty pipeline IDs still have to match.

```sh
cat > transit.csv <<'CSV'
Job Name,Stage,Started At,Finished At,Job Status,Pipeline ID
build-index,build,2026-12-10T08:00:25Z,2026-12-10T08:01:25Z,success,8142
route-schema,build,2026-12-10T08:00:22Z,2026-12-10T08:01:00Z,success,8142
backfill,publish,,,manual,8142
CSV
gatecurve import-gitlab transit.csv --target build-index --output transit.json
```

```text
Imported 2 GitLab jobs to transit.json using stages build.
Fields used: Job Name, Stage, Started At, Finished At.
```

## Analyze the pipeline

```sh
gatecurve analyze postorius.json --output-dir out
```

```text
Modeled pipeline time: 658.559 s. Limited by: qa > test-django52:311
Open report: out/report.html

Target jobs: test-django52:311, test-django52:312, test-django52:313, test-django52:314

Speedup of target jobs  Pipeline time  Then limited by
about 1.22x             560.269 s      qa > coverage

Beyond the last switch, the pipeline stays at 560.269 s. Use --details for the exact speedup.
```

The baseline covers the time from the earliest job creation to the last finish.
Without `created_at`, the clock starts at the earliest job start. A job's fixed
wait is the time from the preceding stage's finish to its start. In the first
stage, the wait starts at the start of the clock. GitLab's own pipeline duration
excludes pending time. [GitLab duration definition](https://docs.gitlab.com/ci/pipelines/#how-pipeline-duration-is-calculated)

The workflow uses whole milliseconds. For finer timestamps, the importer keeps
the rounded finish times and fits each runtime within the rounded stage span.

Making all four test jobs about 1.22 times faster saves 98 seconds. After that,
the `coverage` job sets the finish time. To go below 560.269 seconds, speed up
`coverage` or `qa` too.

This one pipeline cannot show how long jobs take on other days or on busier
runners. It also cannot say whether a change to the tests would make them faster.
