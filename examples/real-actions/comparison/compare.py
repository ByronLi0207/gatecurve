"""Compare three Black pushes using the same reviewed timing model."""

import argparse
import sys
from difflib import unified_diff
from fractions import Fraction
from pathlib import Path

from gatecurve.actions import import_actions_with_provenance
from gatecurve.core import sweep
from gatecurve.formats import certificate_data, read_json, verify_certificate


HERE = Path(__file__).resolve().parent


def seconds(value):
    return str(Fraction(value) / 1000)


def table():
    plan = read_json(HERE.parent / "plan.json")
    captures = (
        HERE / "capture-45524587923.json",
        HERE.parent / "capture.json",
        HERE / "capture-46689770059.json",
    )
    yield "| Run | Observed span (s) | Modeled baseline (s) | Floor (s) | Floor starts at | Baseline witness | Floor witness |"
    yield "| --- | ---: | ---: | ---: | ---: | --- | --- |"
    for path in captures:
        capture = read_json(path)
        workflow, provenance = import_actions_with_provenance(plan, capture)
        segments = sweep(workflow)
        verify_certificate(workflow, certificate_data(workflow, segments))
        floor, baseline = segments[0], segments[-1]
        cutoff = f"{1 / floor.hi}x" if floor.targeted_ms == 0 else "Limit only"
        values = (
            str(capture["run_id"]),
            seconds(provenance["observed_span_ms"]),
            seconds(baseline.fixed_ms + baseline.targeted_ms),
            seconds(floor.fixed_ms),
            cutoff,
            " -> ".join(baseline.path),
            " -> ".join(floor.path),
        )
        yield "| " + " | ".join(values) + " |"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", type=Path, metavar="README", help="compare the generated table against a README")
    options = parser.parse_args()
    generated = list(table())
    print("\n".join(generated))
    if options.check is not None:
        published = [line for line in options.check.read_text(encoding="utf-8").splitlines() if line.startswith("|")]
        if published != generated:
            print("Black comparison table differs from the published README:", file=sys.stderr)
            for line in unified_diff(published, generated, fromfile="README", tofile="replay", lineterm=""):
                print(line, file=sys.stderr)
            return 1
        print("Verified the three-run Black comparison table against the README.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
