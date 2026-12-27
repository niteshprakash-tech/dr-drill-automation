import os
import socket
import time

import pytest

from drdrill.localcluster import LocalCluster, find_bindir


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _skip_reason():
    if find_bindir() is None:
        return "PostgreSQL binaries not installed"
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        return "postgres cannot run as root"
    return None


@pytest.fixture
def cluster(tmp_path):
    """A fresh primary + streaming standby per test (about 2 seconds)."""
    reason = _skip_reason()
    if reason:
        pytest.skip(reason)
    c = LocalCluster(tmp_path / "pg", free_port(), free_port())
    c.create()
    yield c
    c.destroy()


def wait_for(predicate, timeout=10.0, poll=0.05):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(poll)
    return False
