# Contributing

Use Python 3.9 or later. From a checkout:

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install -e '.[test]'
python -m pytest -q
python -m gatecurve demo
python scripts/release_check.py
```

Keep runtime dependencies in the standard library. Cover changes with small examples whose expected result can be checked independently. If you change the report, test its slider and exact interval selection in a modern browser and refresh the README screenshot from the generated demo at a desktop viewport.

For input bugs, contribute a small synthetic reproduction. Keep private workflow metadata, names, URLs, and recorded job data out of fixtures and issue attachments.
