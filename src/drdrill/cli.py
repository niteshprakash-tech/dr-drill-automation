"""Command line: ``drdrill run``, ``drdrill status``, ``drdrill reset``.

* ``run``    — run the failover drill against the Compose stack, write the
               JSON and Markdown reports, print the summary, and exit 1 if the
               drill failed or missed an RTO/RPO objective.
* ``status`` — show each node (up/down, primary or standby, replay lag) and
               where the application is currently pointed.
* ``reset``  — rebuild the stack from scratch (``down -v`` then ``up --wait``)
               and point the application back at the primary. A drill leaves
               the old primary dead and the standby promoted, so run this
               between drills.

Exit codes: 0 pass, 1 drill ran but failed an objective, 2 drill could not run.
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import psycopg

from . import replication, report
from .drill import DrillResult, run_drill
from .endpoints import DEFAULT_PRIMARY, DEFAULT_STANDBY, Endpoint, read_target, write_target
from .failover import ComposeBackend

DEFAULT_COMPOSE = "compose/docker-compose.yml"
DEFAULT_TARGET = "run/app-target.json"
DEFAULT_OUT = "reports"


# ---------------------------------------------------------------- objectives

def check_objectives(result: DrillResult, max_rto: float | None = None,
                     max_lost: int | None = None) -> list[str]:
    """Return the reasons the drill failed (empty list means PASS)."""
    problems: list[str] = []
    if result.rto_seconds is None:
        problems.append("no write was acknowledged after the outage")
    elif max_rto is not None and result.rto_seconds > max_rto:
        problems.append(f"RTO {result.rto_seconds:.3f} s exceeds objective {max_rto:g} s")
    if max_lost is not None and result.rpo.transactions > max_lost:
        problems.append(f"RPO {result.rpo.transactions} lost transactions exceeds "
                        f"objective {max_lost}")
    if result.lost_after_failover:
        problems.append(f"{len(result.lost_after_failover)} writes acknowledged by the "
                        "new primary are missing")
    return problems


# -------------------------------------------------------------------- status

@dataclass
class NodeStatus:
    name: str
    port: int
    up: bool
    role: str | None = None          # "primary" or "standby"
    lag_bytes: int | None = None
    error: str | None = None


def probe(endpoint: Endpoint, primary: Endpoint | None = None) -> NodeStatus:
    try:
        st = replication.standby_status(endpoint)
    except psycopg.Error as exc:
        return NodeStatus(endpoint.name, endpoint.port, False,
                          error=str(exc).strip().splitlines()[0] if str(exc) else
                          type(exc).__name__)
    role = "standby" if st.in_recovery else "primary"
    lag = None
    if st.in_recovery and primary is not None and st.replay_lsn is not None:
        try:
            lag = replication.lag_bytes(replication.primary_lsn(primary), st.replay_lsn)
        except psycopg.Error:
            lag = None
    return NodeStatus(endpoint.name, endpoint.port, True, role, lag)


def format_status(nodes: list[NodeStatus], target: Endpoint | None) -> str:
    lines = [f"{'node':<10}{'port':>6}  {'state':<6}{'role':<9}lag", "-" * 40]
    for n in nodes:
        state = "up" if n.up else "down"
        role = n.role or "-"
        lag = "-" if n.lag_bytes is None else f"{n.lag_bytes} B"
        lines.append(f"{n.name:<10}{n.port:>6}  {state:<6}{role:<9}{lag}")
    writable = [n.name for n in nodes if n.up and n.role == "primary"]
    if len(writable) > 1:
        lines.append(f"WARNING: more than one writable node ({', '.join(writable)}) "
                     "- split brain; run 'drdrill reset'")
    lines.append(f"app target: {target.name} ({target.host}:{target.port})"
                 if target else "app target: not set")
    return "\n".join(lines)


# ------------------------------------------------------------------ commands

def _endpoints(args) -> tuple[Endpoint, Endpoint]:
    p = Endpoint("primary", args.host, args.primary_port)
    s = Endpoint("standby", args.host, args.standby_port)
    return p, s


def cmd_run(args, backend=None, drill=run_drill) -> int:
    primary, standby = _endpoints(args)
    backend = backend or ComposeBackend(args.compose_file)
    try:
        result = drill(backend, primary, standby, args.target_file,
                       warmup=args.warmup, settle=args.settle, timeout=args.timeout)
    except Exception as exc:  # report any failure to start/complete the drill
        print(f"drill could not run: {exc}", file=sys.stderr)
        return 2
    jp, mp = report.write_reports(result, args.out)
    print(report.to_markdown(result))
    problems = check_objectives(result, args.max_rto, args.max_lost)
    for p in problems:
        print(f"FAIL: {p}", file=sys.stderr)
    print(f"reports: {jp} {mp}")
    return 1 if problems else 0


def cmd_status(args, prober=probe) -> int:
    primary, standby = _endpoints(args)
    nodes = [prober(primary, None), prober(standby, primary)]
    try:
        target = read_target(args.target_file)
    except (OSError, ValueError, TypeError):
        target = None
    print(format_status(nodes, target))
    return 0


def cmd_reset(args, backend=None) -> int:
    primary, _ = _endpoints(args)
    backend = backend or ComposeBackend(args.compose_file)
    try:
        backend.down()
        backend.up()
    except subprocess.CalledProcessError as exc:
        print(f"reset failed: {' '.join(exc.cmd)}\n{(exc.stderr or '').strip()}",
              file=sys.stderr)
        return 2
    write_target(args.target_file, primary)
    print(f"stack rebuilt; app target -> {primary.name} ({primary.host}:{primary.port})")
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="drdrill", description=__doc__.splitlines()[0])
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--compose-file", default=DEFAULT_COMPOSE)
    common.add_argument("--target-file", type=Path, default=Path(DEFAULT_TARGET),
                        help="the app's connection target file")
    common.add_argument("--host", default=DEFAULT_PRIMARY.host)
    common.add_argument("--primary-port", type=int, default=DEFAULT_PRIMARY.port)
    common.add_argument("--standby-port", type=int, default=DEFAULT_STANDBY.port)
    sub = ap.add_subparsers(dest="command", required=True)

    r = sub.add_parser("run", parents=[common], help="run the failover drill")
    r.add_argument("--out", type=Path, default=Path(DEFAULT_OUT))
    r.add_argument("--warmup", type=float, default=3.0,
                   help="seconds of writes before the outage")
    r.add_argument("--settle", type=float, default=2.0,
                   help="seconds of writes after repointing")
    r.add_argument("--timeout", type=float, default=60.0)
    r.add_argument("--max-rto", type=float, default=None, metavar="SECONDS",
                   help="fail if RTO is above this objective")
    r.add_argument("--max-lost", type=int, default=None, metavar="TXNS",
                   help="fail if more acknowledged transactions are lost")
    r.set_defaults(func=cmd_run)

    sub.add_parser("status", parents=[common], help="show node roles and lag") \
        .set_defaults(func=cmd_status)
    sub.add_parser("reset", parents=[common], help="rebuild primary + standby") \
        .set_defaults(func=cmd_reset)
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
