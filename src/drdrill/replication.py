"""Replication health checks, run against the standby (and the primary)."""
from __future__ import annotations

from dataclasses import dataclass

import psycopg

from .endpoints import Endpoint

STANDBY_SQL = """
SELECT pg_is_in_recovery(),
       pg_last_wal_receive_lsn()::text,
       pg_last_wal_replay_lsn()::text,
       EXTRACT(EPOCH FROM now() - pg_last_xact_replay_timestamp())
"""


@dataclass
class StandbyStatus:
    in_recovery: bool
    receive_lsn: str | None
    replay_lsn: str | None
    replay_lag_bytes: int | None  # primary's current LSN minus standby replay LSN
    seconds_since_last_replay: float | None

    @property
    def healthy(self) -> bool:
        return self.in_recovery and self.replay_lsn is not None


def lsn_to_int(lsn: str) -> int:
    """Convert a textual LSN like '0/3000148' to a byte position."""
    hi, lo = lsn.split("/")
    return (int(hi, 16) << 32) + int(lo, 16)


def lag_bytes(primary_lsn: str, standby_replay_lsn: str) -> int:
    return max(0, lsn_to_int(primary_lsn) - lsn_to_int(standby_replay_lsn))


def primary_lsn(primary: Endpoint) -> str:
    with psycopg.connect(primary.conninfo(), autocommit=True) as conn:
        return conn.execute("SELECT pg_current_wal_lsn()::text").fetchone()[0]


def standby_status(standby: Endpoint, primary: Endpoint | None = None) -> StandbyStatus:
    with psycopg.connect(standby.conninfo(), autocommit=True) as conn:
        in_rec, recv, replay, since = conn.execute(STANDBY_SQL).fetchone()
    lag = None
    if primary is not None and replay is not None:
        lag = lag_bytes(primary_lsn(primary), replay)
    return StandbyStatus(in_rec, recv, replay, lag,
                         float(since) if since is not None else None)


def streaming_clients(primary: Endpoint) -> list[dict]:
    """Rows from pg_stat_replication on the primary (one per standby)."""
    sql = ("SELECT application_name, state, sync_state, "
           "EXTRACT(EPOCH FROM replay_lag) FROM pg_stat_replication")
    with psycopg.connect(primary.conninfo(), autocommit=True) as conn:
        rows = conn.execute(sql).fetchall()
    return [
        {"application_name": a, "state": s, "sync_state": y,
         "replay_lag_seconds": float(l) if l is not None else None}
        for a, s, y, l in rows
    ]
