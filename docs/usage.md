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

## Set up and run the tests

```sh
git clone https://github.com/ByronLi0207/gatecurve
cd gatecurve
pip install '.[test]'
python -m pytest -q
```
