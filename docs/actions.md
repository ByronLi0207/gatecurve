# Capture a GitHub Actions attempt

Gatecurve imports archived timings with an expanded dependency plan. The [Black example](../examples/real-actions/README.md) includes both inputs and replays offline with the base install. The optional `actions` extra installs PyYAML for public capture and drafting with `--workflow`. For another public run, use the attempt number from the run URL and choose an attempt in which every job completed successfully. The workflow commit must be in the requested repository.

```sh
python -m pip install 'gatecurve[actions] @ git+https://github.com/ByronLi0207/gatecurve'
cache=build/actions-capture/psf-black-46072515738-1
gatecurve capture-actions-plan psf/black 46072515738 1 --output-dir "$cache"
```

The command reads the public attempt record, every page of its jobs, and the workflow file at the recorded commit. It writes the projected job rows to `capture.json`, the pinned workflow to `workflow.yml`, and the source URL, commit, and SHA-256 digests to `source.json`. After an interrupted capture, retry with the same arguments to reuse valid cached pages and fetch invalid or missing pages again. Once `plan.json` exists, keep using it for review and import. Keep `.capture-cache/` local because raw responses can include runner details and other metadata. Check the projected job labels and workflow for sensitive values before sharing. [GitHub attempt jobs API](https://docs.github.com/en/rest/actions/workflow-jobs#list-jobs-for-a-workflow-run-attempt)

## Review the expanded plan

The generated `plan.json` uses each exact display name and a stable `job-<id>` from the archive. For static YAML inputs, Gatecurve suggests edges from literal `needs`, expands static matrices, and matches literal names and names with simple `matrix.<axis>` substitutions. It reports unresolved jobs or dependencies and leaves those decisions for manual review. Expressions, reusable workflows, and job names that cannot be matched to the archive can require manual mapping. [GitHub job dependencies](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax#jobsjob_idneeds)

1. Check the jobs and edges against the workflow at the recorded commit. For each matrix dependency, ensure the plan names every required job ID.
2. Set `target` on the jobs you want to accelerate. An empty target set is valid.
3. Keep `"schema_version": 1` and change `"reviewed": false` to `"reviewed": true` after checking the plan. Previously saved plans also need both fields before import.

To draft from a local archive, run the following. Omit `--workflow` to get just the archived job names and empty dependency lists. Drafting preserves existing plans by default. Use a new output path to compare drafts, or pass `--force` to replace the existing plan intentionally.

```sh
python -m gatecurve draft-actions-plan "$cache/capture.json" \
  --workflow "$cache/workflow.yml" --output "$cache/plan-new.json"
```

## Import and verify

Each plan row must match one successful archived job by exact, unique display name. The importer checks that every archived job is present and that each declared prerequisite finishes before or when its dependent starts. Use an envelope if only some rows include `run_attempt`. For rows without that field, the envelope's attempt number is the caller's declaration.

```sh
report_dir="$cache/analysis"
gatecurve import-actions "$cache/plan.json" "$cache/capture.json" \
  --output "$cache/workflow.json" --provenance-output "$cache/provenance.json"
gatecurve analyze "$cache/workflow.json" \
  --provenance "$cache/provenance.json" --output-dir "$report_dir"
```

Open `report.html` in the analysis directory. `provenance.json` supplies the archived job names and the observed span from the first job start to the last job finish. The modeled baseline uses durations and declared dependencies. Compare the two to see how closely the model matches the archived attempt.

For verification, add `--details` to the `analyze` command, then run `gatecurve verify --output-dir "$report_dir" --check-report`. Verification covers only the jobs and dependencies declared in your plan. A plan with missing dependencies can pass, so compare `needs` with the workflow at the recorded commit. `--check-report` also checks the saved `report.html` for changes. [Verification details](method.md)
