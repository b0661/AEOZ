`make test-ci` fits its number of pytest-xdist workers to the machine instead of at most 8: one per
CPU core at least, three quarters of the hardware threads if that is more, at most one per 2 GiB
of memory; in a container its CPU and memory limits count (`scripts/ci_workers.py`).
`TEST_CI_MAX_WORKERS` still sets it by hand.
