# Three-run Black comparison

The target job was on the modeled baseline critical path in all three runs.
The three exact cutoffs differed and were all below 2x, ranging from
281/221x (about 1.27x) to 139/90x (about 1.54x). The floor witness used
Python 3.11 on `windows-latest` in two runs and Python 3.12 on the same
runner label in one. All three floor witnesses ended at `coveralls-finish`.

| Run | Observed span (s) | Modeled baseline (s) | Floor (s) | Floor starts at | Baseline witness | Floor witness |
| --- | ---: | ---: | ---: | ---: | --- | --- |
| 45524587923 | 298 | 294 | 234 | 281/221x | test-3.11-windows-11-arm -> coveralls-finish | test-3.11-windows-latest -> coveralls-finish |
| 46072515738 | 295 | 291 | 193 | 139/90x | test-3.11-windows-11-arm -> coveralls-finish | test-3.11-windows-latest -> coveralls-finish |
| 46689770059 | 314 | 310 | 211 | 295/196x | test-3.11-windows-11-arm -> coveralls-finish | test-3.12-windows-latest -> coveralls-finish |

From the Gatecurve checkout, after installing the package, regenerate the
table offline. The script verifies the curve certificate for each row. CI also checks the
generated table against this README and fails if the values differ.

```sh
python examples/real-actions/comparison/compare.py
```

The archived reference run is the middle row. The comparison runs were
preselected as the closest earlier and later first-attempt, successful
`main` pushes in the cached workflow-run page, before downloading their
job timing rows. The workflow file at each run's immutable commit has
SHA-256 `75dd758c4dcbacbec49ddf515184275572ccd6dc390c5579bc137d787dece697`.
Each attempt-specific response contained the same 28 unique job names, all
completed successfully on attempt 1. Both comparison candidates passed
these checks. The bundled projections keep job identity, status, attempt,
and timing fields. Each row reuses the same reviewed dependency plan and
the same sole optimization target, `test (3.11, windows-11-arm)`.
[Workflow-run listing](https://api.github.com/repos/psf/black/actions/workflows/test.yml/runs?branch=main&event=push&status=success)

- Earlier run on 2026-11-25 at commit `1e4ab756e6fa080d98b15776b713a9756022f2fa`.
  [Pinned workflow](https://raw.githubusercontent.com/psf/black/1e4ab756e6fa080d98b15776b713a9756022f2fa/.github/workflows/test.yml) · [Attempt jobs](https://api.github.com/repos/psf/black/actions/runs/45524587923/attempts/1/jobs?per_page=100)
- Reference run on 2026-11-27 at commit `573c81eb4628d376165c6c4f6e2893801c150d0f`.
  [Pinned workflow](https://raw.githubusercontent.com/psf/black/573c81eb4628d376165c6c4f6e2893801c150d0f/.github/workflows/test.yml) · [Attempt jobs](https://api.github.com/repos/psf/black/actions/runs/46072515738/attempts/1/jobs?per_page=100)
- Later run on 2026-12-01 at commit `d5018668a3b1e1e35239d63639c4737adc175920`.
  [Pinned workflow](https://raw.githubusercontent.com/psf/black/d5018668a3b1e1e35239d63639c4737adc175920/.github/workflows/test.yml) · [Attempt jobs](https://api.github.com/repos/psf/black/actions/runs/46689770059/attempts/1/jobs?per_page=100)

The rows describe three observed job-duration sets applied to the
unlimited-runner model. Source code, dependency versions, runner state, and
caches can differ between pushes. The modeled cutoffs describe these
attempts and should be checked against measured results after any CI change.
