from drdrill.endpoints import DEFAULT_PRIMARY, Endpoint, read_target, write_target


def test_conninfo_contains_host_port_and_timeout():
    info = Endpoint("x", "db1", 6000).conninfo(connect_timeout=3)
    assert "host=db1" in info and "port=6000" in info
    assert "connect_timeout=3" in info


def test_target_file_round_trip_and_repoint(tmp_path):
    target = tmp_path / "out" / "app_target.json"
    write_target(target, DEFAULT_PRIMARY)
    assert read_target(target) == DEFAULT_PRIMARY
    standby = Endpoint("standby", "localhost", 54322)
    write_target(target, standby)
    assert read_target(target) == standby
    # atomic write leaves no temp files behind
    assert [p.name for p in target.parent.iterdir()] == ["app_target.json"]
