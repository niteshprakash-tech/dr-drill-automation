"""Synthetic application workload: a tiny ``payments`` table and a writer.

Every insert carries a client-side sequence number. The writer remembers
which sequence numbers the database acknowledged (COMMIT returned), so after
a failover we can say exactly which acknowledged payments survived on the
new primary and which were lost — that difference is the RPO.
"""
from __future__ import annotations

import random
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import psycopg

from .endpoints import Endpoint, read_target

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS payments (
    seq         bigint PRIMARY KEY,
    txn_ref     text        NOT NULL,
    amount      numeric(12,2) NOT NULL CHECK (amount > 0),
    written_to  text        NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT clock_timestamp()
);
"""


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def create_schema(endpoint: Endpoint) -> None:
    with psycopg.connect(endpoint.conninfo(), autocommit=True) as conn:
        conn.execute(SCHEMA_SQL)


@dataclass
class WriteResult:
    seq: int
    ok: bool
    at: datetime
    endpoint: str
    error: str | None = None


@dataclass
class Writer:
    """Inserts payments one per transaction against the current target.

    ``target_file`` is re-read on every write, so repointing takes effect on
    the next attempt without restarting the writer.
    """

    target_file: Path
    next_seq: int = 1
    acknowledged: dict[int, datetime] = field(default_factory=dict)
    history: list[WriteResult] = field(default_factory=list)
    rng: random.Random = field(default_factory=lambda: random.Random(42))

    def write_one(self) -> WriteResult:
        seq = self.next_seq
        # Every attempt gets a fresh sequence number. A failed attempt may
        # still have committed (ack lost with the connection), so reusing
        # its number could collide; skipping it keeps the bookkeeping exact.
        self.next_seq += 1
        endpoint = read_target(self.target_file)
        amount = round(self.rng.uniform(10, 50_000), 2)
        try:
            with psycopg.connect(endpoint.conninfo(connect_timeout=1)) as conn:
                conn.execute(
                    "INSERT INTO payments (seq, txn_ref, amount, written_to) "
                    "VALUES (%s, %s, %s, %s)",
                    (seq, f"NEFT{seq:08d}", amount, endpoint.name),
                )
                conn.commit()
        except psycopg.Error as exc:
            result = WriteResult(seq, False, utcnow(), endpoint.name,
                                 type(exc).__name__)
        else:
            result = WriteResult(seq, True, utcnow(), endpoint.name)
            self.acknowledged[seq] = result.at
        self.history.append(result)
        return result

    def run_for(self, seconds: float, interval: float = 0.05) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.write_one()
            time.sleep(interval)

    def run_until(self, stop: "threading.Event", interval: float = 0.05) -> None:
        while not stop.is_set():
            self.write_one()
            stop.wait(interval)


def surviving_seqs(endpoint: Endpoint) -> set[int]:
    with psycopg.connect(endpoint.conninfo()) as conn:
        rows = conn.execute("SELECT seq FROM payments").fetchall()
    return {r[0] for r in rows}
