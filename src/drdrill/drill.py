"""The end-to-end failover drill.

1. Point the app at the primary, create the schema, start the writer.
2. Check the standby is streaming and caught up.
3. Kill the primary (outage starts) and confirm it is down.
4. Promote the standby and wait until it accepts writes.
5. Repoint the app (target file) and let the writer carry on.
6. Stop the writer, compare acknowledged writes with what the new primary
   holds, and compute RTO and RPO.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import failover, metrics, replication
from .endpoints import Endpoint, write_target
from .workload import Writer, create_schema, surviving_seqs, utcnow


@dataclass
class Step:
    name: str
    at: datetime
    seconds_from_outage: float | None = None
    detail: str = ""


@dataclass
class DrillResult:
    started_at: datetime
    outage_at: datetime
    steps: list[Step]
    standby_before: dict
    rto_seconds: float | None
    rpo: metrics.Rpo
    writes_ok: int
    writes_failed: int
    new_primary: str
    lost_after_failover: list[int] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return self.rto_seconds is not None and not self.lost_after_failover


def stamp_offsets(steps: list[Step], outage: datetime) -> list[Step]:
    """Fill ``seconds_from_outage`` for every step at or after the outage.

    Steps before the outage keep ``None``: they are context, not recovery time.
    """
    for s in steps:
        if s.seconds_from_outage is None and s.at >= outage:
            s.seconds_from_outage = round((s.at - outage).total_seconds(), 3)
    return steps


def run_drill(backend: failover.Backend, primary: Endpoint, standby: Endpoint,
              target_file: str | Path, warmup: float = 3.0, settle: float = 2.0,
              interval: float = 0.02, timeout: float = 60.0) -> DrillResult:
    target_file = Path(target_file)
    started = utcnow()
    steps: list[Step] = [Step("drill started", started)]

    write_target(target_file, primary)
    create_schema(primary)
    writer = Writer(target_file)
    stop = threading.Event()
    thread = threading.Thread(target=writer.run_until, args=(stop, interval), daemon=True)
    thread.start()
    try:
        time.sleep(warmup)
        status = replication.standby_status(standby, primary)
        if not status.healthy:
            raise RuntimeError("standby is not streaming; refusing to run the drill")
        steps.append(Step("standby checked", utcnow(),
                          detail=f"in_recovery={status.in_recovery}, "
                                 f"lag_bytes={status.replay_lag_bytes}"))

        outage = utcnow()
        backend.stop(primary.name)
        steps.append(Step("primary killed", outage, 0.0))
        failover.wait_until_down(primary, timeout=timeout)
        down_at = utcnow()
        steps.append(Step("primary confirmed down", down_at))

        failover.promote(standby)
        steps.append(Step("standby promoted", utcnow()))
        failover.wait_until_writable(standby, timeout=timeout)
        writable = utcnow()
        steps.append(Step("new primary accepts writes", writable))

        write_target(target_file, standby)
        repointed = utcnow()
        steps.append(Step("app repointed", repointed, detail=str(target_file)))
        time.sleep(settle)
    finally:
        stop.set()
        thread.join(timeout=10)
    steps.append(Step("writer stopped", utcnow()))

    stamp_offsets(steps, outage)

    surviving = surviving_seqs(standby)
    return DrillResult(
        started_at=started,
        outage_at=outage,
        steps=steps,
        standby_before={"in_recovery": status.in_recovery,
                        "replay_lag_bytes": status.replay_lag_bytes,
                        "seconds_since_last_replay": status.seconds_since_last_replay},
        rto_seconds=metrics.rto_seconds(outage, writer.history, on=standby.name),
        # Every write the old primary acknowledged happened before it was
        # confirmed down (a kill takes a few ms to land), so that is the cut-off.
        rpo=metrics.rpo(down_at, writer.acknowledged, surviving),
        writes_ok=sum(1 for w in writer.history if w.ok),
        writes_failed=sum(1 for w in writer.history if not w.ok),
        new_primary=standby.name,
        lost_after_failover=metrics.lost_after_failover(repointed, writer.acknowledged,
                                                        surviving),
    )
