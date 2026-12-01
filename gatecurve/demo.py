"""A synthetic CI fan-out that changes critical path three times."""

from .core import Job, Workflow


def demo_workflow() -> Workflow:
    return Workflow(
        (
            Job("checkout", 12000),
            Job("compile-native", 300000, ("checkout",), True),
            Job("integration", 20000, ("compile-native",)),
            Job("unit-tests", 160000, ("checkout",), True),
            Job("coverage", 118000, ("unit-tests",)),
            Job("docs-build", 60000, ("checkout",), True),
            Job("link-check", 158000, ("docs-build",)),
            Job("security-scan", 170000, ("checkout",)),
            Job("publish", 18000, ("integration", "coverage", "link-check", "security-scan")),
        )
    )
