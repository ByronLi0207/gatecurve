"""Replay one attempt with local limits on parallel jobs."""

from heapq import heappop, heappush


def gate_time(workflow, gate, durations, start_order, pools, limits):
    """Return the gate finish with fixed job lengths and work-conserving pools."""
    children = {job.id: [] for job in workflow.jobs}
    needs_left = {job.id: len(job.needs) for job in workflow.jobs}
    for job in workflow.jobs:
        for parent in job.needs:
            children[parent].append(job.id)

    # Jobs outside the named groups have their own unrestricted pool.
    free = {None: len(workflow.jobs), **dict(enumerate(limits))}
    ready = {pool: [] for pool in free}
    dispatch = set()
    running = []

    def make_ready(job):
        pool = pools.get(job)
        heappush(ready[pool], (start_order[job], job))
        dispatch.add(pool)

    for job, count in needs_left.items():
        if count == 0:
            make_ready(job)

    now = 0
    while True:
        for pool in dispatch:
            queue = ready[pool]
            while free[pool] and queue:
                _, job = heappop(queue)
                free[pool] -= 1
                heappush(running, (now + durations[job], job))
        dispatch.clear()

        # Release simultaneous finishes before deciding which ready jobs take slots.
        now = running[0][0]
        while running and running[0][0] == now:
            _, job = heappop(running)
            if job == gate:
                return now
            pool = pools.get(job)
            free[pool] += 1
            dispatch.add(pool)
            for child in children[job]:
                needs_left[child] -= 1
                if needs_left[child] == 0:
                    make_ready(child)
