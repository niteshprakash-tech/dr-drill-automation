"""Unit tests for the CLI, the objective checks, step timing and reports.

No database or Docker needed: the drill, backend and node probe are fakes.
"""
import json
from datetime import datetime, timedelta, timezone

import pytest

from drdrill import cli, report
from drdrill.drill import DrillResult, Step, stamp_offsets
from drdrill.endpoints import Endpoint, read_target
from drdrill.metrics import Rpo

T0 = datetime(2026, 12, 27, 10, 0, 0, tzinfo=timezone.utc)


def at(seconds: float) -> datetime:
    return T0 + timedelta(seconds=seconds)


def make_result(rto=1.25, lost=(), lost_after=()) -> DrillResult:
    steps = [Step("drill started", at(-5)), Step("primary killed", at(0), 0.0),
             Step("standby promoted", at(0.8)), Step("app repointed", at(1.2), detail="t.json")]
    stamp_offsets(steps, at(0))
    return DrillResult(
        started_at=at(-5), outage_at=at(0), steps=steps,
        standby_before={"in_recovery": True, "replay_lag_bytes": 0,
                        "seconds_since_last_replay": 0.01},
        rto_seconds=rto, rpo=Rpo(100, list(lost), 0.04 if lost else 0.0),
        writes_ok=150, writes_failed=12, new_primary="standby",
        lost_after_failover=list(lost_after))


class FakeBackend:
    def __init__(self):
        self.calls = []

    def stop(self, node): self.calls.append(("stop", node))
    def start(self, node): self.calls.append(("start", node))
    def up(self): self.calls.append(("up",))
    def down(self): self.calls.append(("down",))


def parse(*argv):
    return cli.build_parser().parse_args(list(argv))


# ---- timing -------------------------------------------------------------

def test_stamp_offsets_only_after_outage_and_rounded():
    steps = [Step("before", at(-2)), Step("kill", at(0)), Step("promote", at(1.23456))]
    stamp_offsets(steps, at(0))
    assert [s.seconds_from_outage for s in steps] == [None, 0.0, 1.235]


def test_stamp_offsets_keeps_values_already_set():
    steps = [Step("kill", at(0.5), 0.0)]
    stamp_offsets(steps, at(0))
    assert steps[0].seconds_from_outage == 0.0


# ---- objectives ---------------------------------------------------------

def test_objectives_pass_when_within_limits():
    assert cli.check_objectives(make_result(rto=1.25), max_rto=5, max_lost=0) == []


def test_objectives_flag_slow_rto_and_data_loss():
    problems = cli.check_objectives(make_result(rto=7.5, lost=[98, 99]),
                                    max_rto=5, max_lost=0)
    assert any("RTO 7.500 s exceeds objective 5 s" in p for p in problems)
    assert any("RPO 2 lost" in p for p in problems)


def test_objectives_fail_when_never_recovered_or_writes_vanish():
    assert cli.check_objectives(make_result(rto=None)) == \
        ["no write was acknowledged after the outage"]
    assert "missing" in cli.check_objectives(make_result(lost_after=[201]))[0]


# ---- report -------------------------------------------------------------

def test_report_dict_and_markdown_from_fixed_result():
    r = make_result(lost=[99])
    d = report.to_dict(r)
    assert d["result"] == "PASS" and d["rto_seconds"] == 1.25
    assert d["rpo"]["transactions_lost"] == 1 and d["rpo"]["lost_seqs"] == [99]
    assert [s["seconds_from_outage"] for s in d["steps"]] == [None, 0.0, 0.8, 1.2]
    md = report.to_markdown(r)
    assert "| RTO (kill primary → first acknowledged write) | 1.250 s |" in md
    assert "| RPO (acknowledged writes lost) | 1 of 100 |" in md
    assert "| standby promoted | 10:00:00.800 | 0.800 |  |" in md


def test_report_shows_fail_and_na_when_not_recovered():
    md = report.to_markdown(make_result(rto=None))
    assert "**Result: FAIL**" in md and "| n/a |" in md


# ---- commands -----------------------------------------------------------

def test_run_writes_reports_and_exits_zero(tmp_path, capsys):
    seen = {}

    def fake_drill(backend, primary, standby, target, **kw):
        seen.update(primary=primary, standby=standby, target=target, **kw)
        return make_result()

    args = parse("run", "--out", str(tmp_path), "--warmup", "1", "--max-rto", "10",
                 "--primary-port", "6001", "--standby-port", "6002")
    assert cli.cmd_run(args, backend=FakeBackend(), drill=fake_drill) == 0
    assert seen["primary"] == Endpoint("primary", "localhost", 6001)
    assert seen["standby"].port == 6002 and seen["warmup"] == 1.0
    assert json.loads((tmp_path / "drill-report.json").read_text())["result"] == "PASS"
    assert "**Result: PASS**" in capsys.readouterr().out


def test_run_exits_one_when_objective_missed(tmp_path, capsys):
    args = parse("run", "--out", str(tmp_path), "--max-rto", "0.5")
    rc = cli.cmd_run(args, backend=FakeBackend(), drill=lambda *a, **k: make_result())
    assert rc == 1
    assert "FAIL: RTO 1.250 s exceeds objective 0.5 s" in capsys.readouterr().err


def test_run_exits_two_when_drill_cannot_start(tmp_path, capsys):
    def broken(*a, **k):
        raise RuntimeError("standby is not streaming; refusing to run the drill")

    rc = cli.cmd_run(parse("run", "--out", str(tmp_path)), backend=FakeBackend(),
                     drill=broken)
    assert rc == 2 and "not streaming" in capsys.readouterr().err
    assert not (tmp_path / "drill-report.json").exists()


def test_reset_rebuilds_stack_and_repoints_app(tmp_path):
    backend = FakeBackend()
    target = tmp_path / "app-target.json"
    assert cli.cmd_reset(parse("reset", "--target-file", str(target)), backend=backend) == 0
    assert backend.calls == [("down",), ("up",)]
    assert read_target(target).name == "primary"


def test_reset_reports_compose_failure_without_traceback(tmp_path, capsys):
    import subprocess

    class Failing(FakeBackend):
        def up(self):
            raise subprocess.CalledProcessError(1, ["docker", "compose", "up"],
                                                stderr="pull access denied")

    target = tmp_path / "t.json"
    rc = cli.cmd_reset(parse("reset", "--target-file", str(target)), backend=Failing())
    assert rc == 2 and "pull access denied" in capsys.readouterr().err
    assert not target.exists()


def test_status_reports_roles_lag_and_target(tmp_path, capsys):
    target = tmp_path / "t.json"
    target.write_text(json.dumps({"name": "standby", "host": "localhost", "port": 54322}))
    nodes = {"primary": cli.NodeStatus("primary", 54321, False, error="refused"),
             "standby": cli.NodeStatus("standby", 54322, True, "primary")}
    rc = cli.cmd_status(parse("status", "--target-file", str(target)),
                        prober=lambda ep, primary: nodes[ep.name])
    out = capsys.readouterr().out
    assert rc == 0
    assert "primary    54321  down  -" in out
    assert "standby    54322  up    primary" in out
    assert "app target: standby (localhost:54322)" in out


def test_status_warns_on_split_brain_and_missing_target(tmp_path):
    nodes = [cli.NodeStatus("primary", 1, True, "primary"),
             cli.NodeStatus("standby", 2, True, "primary"),]
    out = cli.format_status(nodes, None)
    assert "split brain" in out and "app target: not set" in out


def test_main_requires_a_subcommand():
    with pytest.raises(SystemExit):
        cli.main([])


def test_probe_on_local_cluster_before_and_after_failover(cluster):
    from drdrill import failover

    p, s = cluster.endpoint("primary"), cluster.endpoint("standby")
    assert cli.probe(p).role == "primary"
    st = cli.probe(s, p)
    assert st.up and st.role == "standby" and st.lag_bytes is not None
    cluster.stop("primary")
    failover.promote(s)
    assert cli.probe(p).up is False
    assert cli.probe(s, p).role == "primary"
