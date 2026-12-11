# How much faster could pytest-bdd publish?

A release maintainer wants to know how much time speeding up the Python 3.10 test job could save. This case uses the successful first attempt of the pytest-bdd 9.0.1 release, downloaded on 2026-12-10. [Run](https://github.com/pytest-dev/pytest-bdd/actions/runs/41209086486/attempts/1) · [Job timings](https://api.github.com/repos/pytest-dev/pytest-bdd/actions/runs/41209086486/attempts/1/jobs?per_page=100&page=1)

The build runs before all test jobs. Publishing waits for the build and every test job. The pinned workflow is MIT-licensed. The bundled inputs contain the job timings, dependency links, and display names. [Workflow](https://github.com/pytest-dev/pytest-bdd/blob/aad3bf4350cd4feb9716ba4e81590459e9e0dbbe/.github/workflows/main.yml) · [MIT license](https://github.com/pytest-dev/pytest-bdd/blob/aad3bf4350cd4feb9716ba4e81590459e9e0dbbe/LICENSE.txt)

## Prepare the input

For offline replay, save [workflow.json](../examples/pytest-bdd/workflow.json) and [provenance.json](../examples/pytest-bdd/provenance.json) in an empty working directory. Install the base package as shown in the [README](../README.md#install), then skip to the analysis.

To prepare those files from GitHub, install the Actions extra in your activated environment and capture the attempt.

```sh
pip install 'gatecurve[actions] @ git+https://github.com/ByronLi0207/gatecurve'
gatecurve capture-actions-plan pytest-dev/pytest-bdd 41209086486 1 --output-dir pytest-bdd
```

Check the draft against `pytest-bdd/workflow.yml`. Each test needs `Build package`. The upload job needs the build and all the tests. Use `jq` to mark the reviewed plan and select the Python 3.10 test as the target.

```sh
jq '.reviewed = true | (.jobs[] | select(.name == "test-run (3.10, py3.10, false, false)").target) = true' \
  pytest-bdd/plan.json > release-plan.json
gatecurve import-actions release-plan.json pytest-bdd/capture.json \
  --output workflow.json --provenance-output provenance.json
```

## Analyze the release

```sh
gatecurve analyze workflow.json --provenance provenance.json --output-dir out
```

From the checkout root, run the same analysis with the bundled files.

```sh
gatecurve analyze examples/pytest-bdd/workflow.json --provenance examples/pytest-bdd/provenance.json --output-dir out
```

```text
Modeled pipeline time: 400 s. Limited by: Build package > test-run (3.10, py3.10, false, false) > Upload release to PyPI
Observed job span: 404 s (first job start to last job finish).
Open report: out/report.html

Target jobs: test-run (3.10, py3.10, false, false)

Speedup of target jobs  Pipeline time  Then limited by
about 1.12x             362 s          Build package > test-run (3.11, py3.11, false, false) > Upload release to PyPI

Beyond the last switch, the pipeline stays at 362 s. Use --details for the exact speedup.
```

Open `out/report.html` to explore the curve. At about 1.12× speedup, the Python 3.11 test job takes over. Speeding up the Python 3.10 job alone can save at most 38 seconds in this model.

The 404-second span includes waiting between jobs. The model starts each job as soon as its prerequisites finish. This attempt cannot show how much time a code change would save across future releases or how long jobs will wait for runners.
