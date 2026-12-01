# Contributing

Use Python 3.9 or later. From a checkout:

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install '.[test]'
python -m pytest -q
python -m gatecurve demo
python -m gatecurve verify build/demo/workflow.json build/demo/certificate.json
python scripts/release_check.py --history
```

For an editable installation, run `python -m pip install --upgrade pip` in the virtual environment before `python -m pip install -e '.[test]'`. The standard test setup above also works with pip 21.2.4 bundled with early Python 3.9 releases.

Keep runtime dependencies in the standard library. Cover changes with small examples whose expected result can be checked independently. If you change the report, test its slider and exact interval selection in a modern browser and refresh the README screenshot from the generated demo at a desktop viewport. CI also checks fractional durations and a seven-interval curve with repeated colors.

From a full checkout of the intended release ref, run the history scan above and build the offline attachment with `python -m scripts.build_release_asset`.

For input bugs, contribute a small synthetic reproduction. Keep private workflow metadata, names, URLs, and recorded job data out of fixtures and issue attachments.
