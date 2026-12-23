"""A container's memory is measured as `docker stats` shows it, without the file cache (pattern 183).

The ML service's memory bound read the raw `usage`, which counts page cache, so it passed or failed with the runner's disk. These
run the arithmetic on the shapes the daemon returns; the bound itself stays in the integration test, which needs the real image.
"""
from tests.containers import working_set_bytes

MIB = 1024 * 1024


def test_the_file_cache_is_taken_out_of_the_usage_on_cgroup_v2():
    # What the real ML service image reported when measured: 931 MiB anonymous, 381 MiB cache, 1,332 MiB usage.
    memory = {"usage": 1332 * MIB, "stats": {"anon": 931 * MIB, "file": 381 * MIB, "inactive_file": 381 * MIB, "active_file": 0}}

    assert working_set_bytes(memory) == 951 * MIB


def test_cgroup_v1_names_the_cache_total_inactive_file_and_that_is_the_one_taken_out():
    memory = {"usage": 1000 * MIB, "stats": {"cache": 300 * MIB, "total_inactive_file": 250 * MIB, "inactive_file": 10 * MIB}}

    assert working_set_bytes(memory) == 750 * MIB


def test_a_daemon_that_reports_no_cache_leaves_the_usage_as_it_is():
    assert working_set_bytes({"usage": 900 * MIB}) == 900 * MIB
    assert working_set_bytes({"usage": 900 * MIB, "stats": {}}) == 900 * MIB
    assert working_set_bytes({"usage": 900 * MIB, "stats": None}) == 900 * MIB


def test_a_cache_larger_than_the_usage_is_a_bad_report_and_is_not_subtracted():
    memory = {"usage": 500 * MIB, "stats": {"inactive_file": 800 * MIB}}

    assert working_set_bytes(memory) == 500 * MIB


def test_two_runs_with_the_same_process_memory_and_different_cache_have_the_same_working_set():
    quiet = {"usage": 1200 * MIB, "stats": {"inactive_file": 100 * MIB}}
    cold = {"usage": 1600 * MIB, "stats": {"inactive_file": 500 * MIB}}

    assert working_set_bytes(quiet) == working_set_bytes(cold) == 1100 * MIB
