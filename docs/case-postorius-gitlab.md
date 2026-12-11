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

[Install gatecurve](../README.md#install). In an empty folder, download the job
list and write a timing CSV. GitLab job names such as `test-django52: [311]`
contain spaces and brackets, so the command drops those characters.
[Prepared CSV](../examples/postorius-pipeline.csv)

```sh
curl -fsS -o jobs.json "https://gitlab.com/api/v4/projects/mailman%2Fpostorius/pipelines/3181255976/jobs?per_page=100"
jq -r '"id,duration_s,needs,target", (sort_by(.id)[] |
  [(.name | gsub("[^A-Za-z0-9_.:-]"; "")), (.duration * 1000 | round / 1000),
   (if .stage == "test" then "qa" else "" end), (.name | startswith("test-django52"))] | @csv)' \
  jobs.json > postorius.csv
```

The four `test-django52` jobs are the targets. The `released` job is allowed to
fail and failed in this run. It took 100 seconds, so it does not change the result.

## Analyze the pipeline

```sh
gatecurve analyze postorius.csv --output-dir out
```

```text
Modeled pipeline time: 656.068 s. Limited by: qa > test-django52:311
Open report: out/report.html

Target jobs: test-django52:311, test-django52:312, test-django52:313, test-django52:314

Speedup of target jobs  Pipeline time  Then limited by
about 1.22x             557.981 s      qa > coverage

Beyond the last switch, the pipeline stays at 557.981 s. Use --details for the exact speedup.
```

GitLab reports a pipeline duration of 656 seconds, the same as the model.
Making all four test jobs about 1.22 times faster saves 98 seconds. After that,
the `coverage` job sets the finish time, so faster tests alone save nothing more.
To go below 558 seconds, speed up `coverage` or `qa` too.

This one pipeline cannot show how long jobs take on other days or on busier
runners. It also cannot say whether a change to the tests would make them faster.
