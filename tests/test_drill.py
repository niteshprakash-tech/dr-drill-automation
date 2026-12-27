import json

from drdrill import report
from drdrill.drill import run_drill


def test_full_drill_on_local_cluster_writes_reports(cluster, tmp_path):
    result = run_drill(cluster, cluster.endpoint("primary"), cluster.endpoint("standby"),
                       tmp_path / "target.json", warmup=1.0, settle=1.0)
    assert result.passed
    assert 0 < result.rto_seconds < 30
    assert result.writes_ok > 20
    # Recovery can only be a write on the new primary, i.e. after repointing.
    repointed = next(s for s in result.steps if s.name == "app repointed")
    assert result.rto_seconds >= repointed.seconds_from_outage
    names = [s.name for s in result.steps]
    assert names.index("primary killed") < names.index("standby promoted") \
        < names.index("app repointed")

    jp, mp = report.write_reports(result, tmp_path / "reports")
    data = json.loads(jp.read_text())
    assert data["result"] == "PASS" and data["new_primary"] == "standby"
    assert data["rpo"]["transactions_lost"] == len(data["rpo"]["lost_seqs"])
    md = mp.read_text()
    assert "**Result: PASS**" in md and "| primary killed |" in md
