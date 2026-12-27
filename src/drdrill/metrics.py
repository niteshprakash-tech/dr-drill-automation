"""RTO and RPO from the writer's own record of what happened.

* RTO (recovery time): from the moment the primary was killed to the first
  write the application got acknowledged afterwards (on the new primary).
* RPO (data loss): payments the old primary acknowledged before it was
  confirmed down that are missing on the new primary. Reported as a count and as the time
  window they span (last acknowledged write minus last surviving one).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Iterable

from .workload import WriteResult


def rto_seconds(outage_at: datetime, writes: Iterable[WriteResult],
                on: str | None = None) -> float | None:
    """Seconds to the first acknowledged write after ``outage_at`` (None if none).

    ``on`` restricts the count to writes on the new primary. Without it, a
    write the old primary acknowledged in the moment between the kill being
    issued and the process actually dying would count as "recovered" and
    make the RTO look almost zero.
    """
    recovered = [w.at for w in writes
                 if w.ok and w.at > outage_at and (on is None or w.endpoint == on)]
    if not recovered:
        return None
    return (min(recovered) - outage_at).total_seconds()


@dataclass
class Rpo:
    acknowledged_before_outage: int
    lost_seqs: list[int]
    seconds: float

    @property
    def transactions(self) -> int:
        return len(self.lost_seqs)


def rpo(outage_at: datetime, acknowledged: dict[int, datetime],
        surviving: set[int]) -> Rpo:
    before = {seq: at for seq, at in acknowledged.items() if at <= outage_at}
    lost = sorted(seq for seq in before if seq not in surviving)
    if not lost:
        return Rpo(len(before), [], 0.0)
    last_ack = max(before[s] for s in lost)
    kept = [at for seq, at in before.items() if seq in surviving]
    # If nothing survived at all, the window starts at the first lost write.
    window_start = max(kept) if kept else min(before[s] for s in lost)
    return Rpo(len(before), lost, (last_ack - window_start).total_seconds())


def lost_after_failover(failover_at: datetime, acknowledged: dict[int, datetime],
                        surviving: set[int]) -> list[int]:
    """Writes acknowledged by the new primary that are missing (should be none)."""
    return sorted(s for s, at in acknowledged.items()
                  if at > failover_at and s not in surviving)
