import pytest

from drdrill import failover, replication
from drdrill.endpoints import write_target
from drdrill.workload import Writer, create_schema, surviving_seqs
from conftest import wait_for


def test_compose_backend_kills_and_starts_services():
    calls = []
    backend = failover.ComposeBackend("c.yml", runner=lambda cmd, **kw: calls.append(cmd))
    backend.stop("primary")
    backend.start("primary")
    assert calls == [
        ["docker", "compose", "-f", "c.yml", "kill", "-s", "SIGKILL", "primary"],
        ["docker", "compose", "-f", "c.yml", "start", "primary"],
    ]


def test_standby_rejects_writes_before_promotion(cluster):
    assert not failover.accepts_writes(cluster.endpoint("standby"))
    assert failover.accepts_writes(cluster.endpoint("primary"))


def test_wait_until_writable_times_out_on_standby(cluster):
    with pytest.raises(failover.FailoverTimeout):
        failover.wait_until_writable(cluster.endpoint("standby"), timeout=0.5)


def test_failover_and_repoint_keeps_the_app_writing(cluster, tmp_path):
    primary, standby = cluster.endpoint("primary"), cluster.endpoint("standby")
    create_schema(primary)
    target = tmp_path / "target.json"
    write_target(target, primary)
    w = Writer(target)
    w.run_for(0.5)
    before = set(w.acknowledged)
    assert wait_for(lambda: replication.standby_status(standby, primary).replay_lag_bytes == 0)

    cluster.stop("primary")
    failover.wait_until_down(primary, timeout=5)
    assert not w.write_one().ok            # app is down until repointed

    assert failover.promote(standby)
    failover.wait_until_writable(standby, timeout=10)
    assert not replication.standby_status(standby).in_recovery

    write_target(target, standby)          # repoint the app
    after = w.write_one()
    assert after.ok and after.endpoint == "standby"
    assert before | {after.seq} <= surviving_seqs(standby)
