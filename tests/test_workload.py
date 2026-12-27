from drdrill.endpoints import write_target
from drdrill.workload import Writer, create_schema, surviving_seqs
from conftest import wait_for


def test_writer_acknowledges_and_rows_replicate(cluster, tmp_path):
    primary, standby = cluster.endpoint("primary"), cluster.endpoint("standby")
    create_schema(primary)
    target = tmp_path / "target.json"
    write_target(target, primary)

    w = Writer(target)
    for _ in range(20):
        assert w.write_one().ok
    assert sorted(w.acknowledged) == list(range(1, 21))
    assert surviving_seqs(primary) == set(range(1, 21))
    assert wait_for(lambda: surviving_seqs(standby) == set(range(1, 21)))


def test_failed_attempt_is_recorded_and_skips_its_seq(cluster, tmp_path):
    primary = cluster.endpoint("primary")
    create_schema(primary)
    target = tmp_path / "target.json"
    write_target(target, primary)
    w = Writer(target)
    assert w.write_one().ok
    cluster.stop("primary")
    failed = w.write_one()
    assert not failed.ok and failed.seq == 2 and failed.error
    assert 2 not in w.acknowledged and w.next_seq == 3
