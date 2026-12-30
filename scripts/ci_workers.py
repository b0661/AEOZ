#!/usr/bin/env python3
"""Print how many pytest-xdist workers a full test run (``make test-ci``) starts on this machine.

One worker per CPU core at least; a CPU with more hardware threads than cores (SMT,
hyper-threading) gets three quarters of its threads if that is more: the 8 cores and 16 threads
of a Ryzen 7 5700X give 12 workers, 4 cores without SMT give 4. Memory caps the count at one
worker per ``GIB_PER_WORKER`` of the memory the tests may use: the machine's, or the limit of the
container (cgroup) if lower. 8 workers passed in 16 GB and in the 10 GiB of the AI sandbox;
32 workers in 16 GB ran out of memory. A container with a CPU limit (cgroup ``cpu.max``, e.g. ``cpus: 4.0`` in
``ai/compose.yaml``) counts as that many cores without SMT: its workers would only share the
CPUs.

Usage::

    python scripts/ci_workers.py
"""

import os
import sys
from pathlib import Path

import psutil

#: Memory one worker needs, in GiB, with a margin.
GIB_PER_WORKER = 2
#: Memory limit of a cgroup v2 container; "max" if it has none.
CGROUP_MEMORY_MAX = Path("/sys/fs/cgroup/memory.max")
#: CPU limit of a cgroup v2 container: "<quota> <period>" in microseconds, quota "max" if none.
CGROUP_CPU_MAX = Path("/sys/fs/cgroup/cpu.max")


def ci_workers(cores: int | None, threads: int | None, memory_bytes: int | None) -> int:
    """The number of workers for the cores, threads and memory of the machine.

    Args:
        cores: Physical CPU cores; None if unknown.
        threads: Hardware threads (logical CPUs); None if unknown.
        memory_bytes: Memory the tests may use; None if unknown.

    Returns:
        At least the cores, three quarters of the threads if more, at most one per
        ``GIB_PER_WORKER`` of memory; at least 1.
    """
    workers = max(cores or threads or 1, (threads or 0) * 3 // 4)
    if memory_bytes:
        workers = min(workers, int(memory_bytes / (GIB_PER_WORKER * 2**30)))
    return max(1, workers)


def memory_limit() -> int:
    """The memory of the machine, or the lower limit of the container it runs in."""
    total = psutil.virtual_memory().total
    try:
        limit = CGROUP_MEMORY_MAX.read_text(encoding="utf-8").strip()
    except OSError:  # no cgroup v2, e.g. macOS or Windows
        return total
    return min(total, int(limit)) if limit.isdigit() else total


def cpu_limit() -> int | None:
    """The CPUs a container may use, rounded down, at least 1; None without a limit."""
    try:
        quota, _, period = CGROUP_CPU_MAX.read_text(encoding="utf-8").strip().partition(" ")
    except OSError:  # no cgroup v2, e.g. macOS or Windows
        return None
    if not quota.isdigit() or not period.isdigit() or int(period) == 0:
        return None
    return max(1, int(quota) // int(period))


def main() -> int:
    """Print the number of workers.

    Returns:
        The exit code, 0.
    """
    cores = psutil.cpu_count(logical=False)
    threads = psutil.cpu_count() or os.cpu_count()
    limit = cpu_limit()
    if limit is not None and limit < (threads or limit + 1):
        cores = threads = limit  # the container's CPUs, without SMT
    print(ci_workers(cores, threads, memory_limit()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
