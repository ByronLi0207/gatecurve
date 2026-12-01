"""Compare three Black pushes using the same reviewed timing model."""

from fractions import Fraction
from pathlib import Path

from gatecurve.actions import import_actions_with_provenance
from gatecurve.core import sweep
from gatecurve.formats import certificate_data, read_json, verify_certificate


HERE = Path(__file__).resolve().parent


def seconds(value):
    return str(Fraction(value) / 1000)


def main():
    plan = read_json(HERE.parent / "plan.json")
    captures = (
        HERE / "capture-45524587923.json",
        HERE.parent / "capture.json",
        HERE / "capture-46689770059.json",
    )
    print("| Run | Observed span (s) | Modeled baseline (s) | Floor (s) | Floor starts at | Baseline witness | Floor witness |")
    print("| --- | ---: | ---: | ---: | ---: | --- | --- |")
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
        print("| " + " | ".join(values) + " |")


if __name__ == "__main__":
    main()
