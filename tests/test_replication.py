import pytest

from drdrill import replication
from drdrill.workload import Writer, create_schema
from drdrill.endpoints import write_target
from conftest import wait_for


@pytest.mark.parametrize("lsn,expected", [
    ("0/0", 0),
    ("0/3000148", 0x3000148),
    ("1/0", 1 << 32),
    ("A/FF", (10 << 32) + 255),
])
def test_lsn_to_int(lsn, expected):
    assert replication.lsn_to_int(lsn) == expected


def test_lag_bytes_never_negative():
    assert replication.lag_bytes("0/3000200", "0/3000100") == 0x100
    assert replication.lag_bytes("0/3000100", "0/3000200") == 0


def test_standby_is_streaming_and_catches_up(cluster, tmp_path):
    primary, standby = cluster.endpoint("primary"), cluster.endpoint("standby")
    status = replication.standby_status(standby, primary)
    assert status.in_recovery and status.healthy

    clients = replication.streaming_clients(primary)
    assert len(clients) == 1 and clients[0]["state"] == "streaming"

    create_schema(primary)
    target = tmp_path / "target.json"
    write_target(target, primary)
    Writer(target).run_for(0.5)
    assert wait_for(lambda: replication.standby_status(standby, primary).replay_lag_bytes == 0)
