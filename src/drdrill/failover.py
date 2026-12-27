"""Failover steps: stop the primary, promote the standby, wait for writes.

Stopping and starting nodes is the only part that depends on *where* the
databases run, so it sits behind a tiny backend interface:
``ComposeBackend`` for the Docker Compose stack (used by the CLI and CI) and
``drdrill.localcluster.LocalCluster`` for plain ``pg_ctl`` clusters (used by
the integration tests). Promotion is done in SQL with ``pg_promote()``, which
works the same on both.
"""
from __future__ import annotations

import subprocess
import time
from pathlib import Path
from typing import Protocol

import psycopg

from .endpoints import Endpoint


class Backend(Protocol):
    def stop(self, node: str) -> None: ...
    def start(self, node: str) -> None: ...


class ComposeBackend:
    """Controls services in compose/docker-compose.yml via ``docker compose``."""

    def __init__(self, compose_file: str | Path = "compose/docker-compose.yml",
                 runner=subprocess.run):
        self.compose_file = str(compose_file)
        self._run = runner

    def _compose(self, *args: str) -> None:
        self._run(["docker", "compose", "-f", self.compose_file, *args],
                  check=True, capture_output=True, text=True)

    def stop(self, node: str) -> None:
        # SIGKILL, not a clean shutdown: a DR drill should simulate a crash,
        # where the primary gets no chance to flush WAL to the standby.
        self._compose("kill", "-s", "SIGKILL", node)

    def start(self, node: str) -> None:
        self._compose("start", node)

    def up(self) -> None:
        self._compose("up", "-d", "--wait")

    def down(self) -> None:
        self._compose("down", "-v")


class FailoverTimeout(RuntimeError):
    pass


def is_down(endpoint: Endpoint) -> bool:
    try:
        with psycopg.connect(endpoint.conninfo(connect_timeout=1)):
            return False
    except psycopg.OperationalError:
        return True


def wait_until_down(endpoint: Endpoint, timeout: float = 30, poll: float = 0.1) -> float:
    start = time.monotonic()
    while time.monotonic() - start < timeout:
        if is_down(endpoint):
            return time.monotonic() - start
        time.sleep(poll)
    raise FailoverTimeout(f"{endpoint.name} still accepting connections after {timeout}s")


def promote(standby: Endpoint, wait_seconds: int = 60) -> bool:
    """Ask the standby to leave recovery. Returns pg_promote()'s result."""
    with psycopg.connect(standby.conninfo(), autocommit=True) as conn:
        return bool(conn.execute("SELECT pg_promote(true, %s)",
                                 (wait_seconds,)).fetchone()[0])


def accepts_writes(endpoint: Endpoint) -> bool:
    """True when the node is out of recovery and a write transaction commits."""
    try:
        with psycopg.connect(endpoint.conninfo(connect_timeout=1)) as conn:
            if conn.execute("SELECT pg_is_in_recovery()").fetchone()[0]:
                return False
            conn.execute("CREATE TABLE IF NOT EXISTS drill_probe "
                         "(id int PRIMARY KEY, at timestamptz)")
            conn.execute("INSERT INTO drill_probe VALUES (1, clock_timestamp()) "
                         "ON CONFLICT (id) DO UPDATE SET at = EXCLUDED.at")
            conn.commit()
            return True
    except psycopg.Error:
        return False


def wait_until_writable(endpoint: Endpoint, timeout: float = 60, poll: float = 0.1) -> float:
    """Poll until ``endpoint`` accepts writes; return seconds waited."""
    start = time.monotonic()
    while time.monotonic() - start < timeout:
        if accepts_writes(endpoint):
            return time.monotonic() - start
        time.sleep(poll)
    raise FailoverTimeout(f"{endpoint.name} not writable after {timeout}s")
