"""Tests for the script that sizes the pytest-xdist workers of ``make test-ci``."""

from pathlib import Path
from typing import Optional

import pytest
from conftest import load_script

ci_workers_script = load_script("ci_workers")
GIB = 2**30


class TestCiWorkers:
    @pytest.mark.parametrize(
        ("cores", "threads", "memory", "expected"),
        [
            (8, 16, 64 * GIB, 12),  # SMT: 3/4 of the threads
            (4, 4, 64 * GIB, 4),  # no SMT: one per core
            (4, 5, 64 * GIB, 4),  # 3/4 of the threads below the cores: the cores
            (8, 16, 10 * GIB, 5),  # memory caps it: a sandbox of 10 GiB
            (32, 64, 16 * GIB, 8),  # memory caps it: 32 workers ran out of 16 GB
            (8, 16, None, 12),  # memory unknown: no cap
            (None, None, None, 1),  # nothing known
            (4, 8, GIB // 2, 1),  # always one at least
        ],
    )
    def test_cpu_and_memory(
        self, cores: Optional[int], threads: Optional[int], memory: Optional[int], expected: int
    ) -> None:
        assert ci_workers_script.ci_workers(cores, threads, memory) == expected

    @pytest.mark.parametrize(
        ("cgroup", "expected"),
        [("max\n", 64 * GIB), (f"{10 * GIB}\n", 10 * GIB), (None, 64 * GIB)],
        ids=["no-limit", "container-limit", "no-cgroup"],
    )
    def test_memory_limit_of_the_container(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cgroup: Optional[str], expected: int
    ) -> None:
        path = tmp_path / "memory.max"
        if cgroup is not None:
            path.write_text(cgroup, encoding="utf-8")
        monkeypatch.setattr(ci_workers_script, "CGROUP_MEMORY_MAX", path)
        monkeypatch.setattr(
            ci_workers_script.psutil, "virtual_memory", lambda: type("M", (), {"total": 64 * GIB})
        )
        assert ci_workers_script.memory_limit() == expected

    @pytest.mark.parametrize(
        ("cpu_max", "expected"),
        [("400000 100000\n", 4), ("50000 100000\n", 1), ("max 100000\n", None), (None, None)],
        ids=["four-cpus", "half-a-cpu", "no-limit", "no-cgroup"],
    )
    def test_cpu_limit_of_the_container(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        cpu_max: Optional[str],
        expected: Optional[int],
    ) -> None:
        path = tmp_path / "cpu.max"
        if cpu_max is not None:
            path.write_text(cpu_max, encoding="utf-8")
        monkeypatch.setattr(ci_workers_script, "CGROUP_CPU_MAX", path)
        assert ci_workers_script.cpu_limit() == expected
