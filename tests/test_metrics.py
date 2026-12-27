from datetime import datetime, timedelta, timezone

from drdrill import metrics
from drdrill.workload import WriteResult

T0 = datetime(2026, 12, 27, 6, 0, 0, tzinfo=timezone.utc)


def at(s: float) -> datetime:
    return T0 + timedelta(seconds=s)


def test_rto_is_time_to_first_ok_write_after_outage():
    writes = [WriteResult(1, True, at(-1), "primary"),
              WriteResult(2, False, at(0.5), "primary", "OperationalError"),
              WriteResult(3, False, at(1.0), "primary", "OperationalError"),
              WriteResult(4, True, at(2.25), "standby"),
              WriteResult(5, True, at(2.5), "standby")]
    assert metrics.rto_seconds(T0, writes) == 2.25


def test_rto_ignores_late_acks_from_the_dying_primary():
    # The kill was issued at T0 but the old primary still acknowledged one
    # write 20 ms later; recovery is the first write on the new primary.
    writes = [WriteResult(1, True, at(0.02), "primary"),
              WriteResult(2, False, at(0.5), "primary", "OperationalError"),
              WriteResult(3, True, at(1.75), "standby")]
    assert metrics.rto_seconds(T0, writes) == 0.02
    assert metrics.rto_seconds(T0, writes, on="standby") == 1.75


def test_rto_none_when_app_never_recovers():
    writes = [WriteResult(1, True, at(-1), "primary"),
              WriteResult(2, False, at(1), "primary", "OperationalError")]
    assert metrics.rto_seconds(T0, writes) is None


def test_rpo_zero_when_everything_survived():
    acked = {1: at(-2), 2: at(-1), 3: at(3)}
    r = metrics.rpo(T0, acked, {1, 2, 3})
    assert r.transactions == 0 and r.seconds == 0.0
    assert r.acknowledged_before_outage == 2


def test_rpo_counts_lost_tail_and_its_window():
    acked = {1: at(-3), 2: at(-2), 3: at(-1.5), 4: at(-0.5), 5: at(4)}
    r = metrics.rpo(T0, acked, surviving={1, 2, 5})
    assert r.lost_seqs == [3, 4]
    assert r.seconds == 1.5           # last lost (-0.5) minus last kept (-2)


def test_lost_after_failover_flags_missing_new_writes():
    acked = {1: at(-1), 7: at(3), 8: at(3.1)}
    assert metrics.lost_after_failover(at(2), acked, {1, 7}) == [8]
    assert metrics.lost_after_failover(at(2), acked, {1, 7, 8}) == []
