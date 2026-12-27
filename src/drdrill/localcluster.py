"""A primary + streaming standby built from plain PostgreSQL binaries.

Used by the integration tests (and anywhere Docker is not available). It sets
up the same topology as compose/: a replication slot, ``pg_basebackup -R``
for the standby, and hot standby on. Must not run as root (postgres refuses).
"""
from __future__ import annotations

import glob
import shutil
import subprocess
from pathlib import Path

from .endpoints import Endpoint


def find_bindir() -> Path | None:
    on_path = shutil.which("pg_ctl")
    if on_path:
        return Path(on_path).parent
    candidates = sorted(glob.glob("/usr/lib/postgresql/*/bin/pg_ctl"))
    return Path(candidates[-1]).parent if candidates else None


class LocalCluster:
    def __init__(self, base_dir: Path, primary_port: int, standby_port: int,
                 bindir: Path | None = None):
        self.base = Path(base_dir)
        self.bindir = bindir or find_bindir()
        if self.bindir is None:
            raise RuntimeError("PostgreSQL binaries (pg_ctl) not found")
        self.ports = {"primary": primary_port, "standby": standby_port}
        self.dirs = {"primary": self.base / "primary", "standby": self.base / "standby"}

    def endpoint(self, node: str) -> Endpoint:
        return Endpoint(node, "127.0.0.1", self.ports[node])

    def _bin(self, name: str, *args: str) -> None:
        subprocess.run([str(self.bindir / name), *args], check=True,
                       capture_output=True, text=True)

    def _pg_ctl(self, node: str, *args: str) -> None:
        self._bin("pg_ctl", "-D", str(self.dirs[node]), "-l",
                  str(self.base / f"{node}.log"), *args)

    def create(self) -> None:
        self.base.mkdir(parents=True, exist_ok=True)
        p = self.dirs["primary"]
        self._bin("initdb", "-D", str(p), "-U", "drdrill", "--auth=trust")
        with open(p / "postgresql.conf", "a") as fh:
            fh.write(
                f"\nport = {self.ports['primary']}\n"
                "listen_addresses = '127.0.0.1'\n"
                f"unix_socket_directories = '{self.base}'\n"
                "wal_level = replica\nmax_wal_senders = 10\n"
                "hot_standby = on\nwal_keep_size = '64MB'\n"
            )
        self.start("primary")
        self._bin("createdb", "-h", "127.0.0.1", "-p", str(self.ports["primary"]),
                  "-U", "drdrill", "drdrill")
        self._bin("psql", "-h", "127.0.0.1", "-p", str(self.ports["primary"]),
                  "-U", "drdrill", "-d", "drdrill", "-c",
                  "SELECT pg_create_physical_replication_slot('standby_slot')")
        s = self.dirs["standby"]
        self._bin("pg_basebackup", "-h", "127.0.0.1", "-p", str(self.ports["primary"]),
                  "-U", "drdrill", "-D", str(s), "-X", "stream",
                  "-S", "standby_slot", "-R", "--checkpoint=fast")
        with open(s / "postgresql.auto.conf", "a") as fh:
            fh.write(f"port = {self.ports['standby']}\n")
        self.start("standby")

    def start(self, node: str) -> None:
        self._pg_ctl(node, "-w", "start")

    def stop(self, node: str) -> None:
        # Immediate mode: no checkpoint, no WAL flush to the standby — a crash.
        self._pg_ctl(node, "-m", "immediate", "-w", "stop")

    def destroy(self) -> None:
        for node in ("standby", "primary"):
            try:
                self.stop(node)
            except subprocess.CalledProcessError:
                pass
        shutil.rmtree(self.base, ignore_errors=True)
