"""JSON and Markdown drill reports."""
from __future__ import annotations

import json
from pathlib import Path

from .drill import DrillResult


def _fmt(seconds: float | None) -> str:
    return "n/a" if seconds is None else f"{seconds:.3f} s"


def to_dict(r: DrillResult) -> dict:
    return {
        "result": "PASS" if r.passed else "FAIL",
        "started_at": r.started_at.isoformat(),
        "outage_at": r.outage_at.isoformat(),
        "new_primary": r.new_primary,
        "rto_seconds": None if r.rto_seconds is None else round(r.rto_seconds, 3),
        "rpo": {
            "transactions_lost": r.rpo.transactions,
            "seconds": round(r.rpo.seconds, 3),
            "acknowledged_before_outage": r.rpo.acknowledged_before_outage,
            "lost_seqs": r.rpo.lost_seqs,
        },
        "writes": {"acknowledged": r.writes_ok, "failed": r.writes_failed},
        "lost_after_failover": r.lost_after_failover,
        "standby_before": r.standby_before,
        "steps": [
            {"step": s.name, "at": s.at.isoformat(),
             "seconds_from_outage": s.seconds_from_outage, "detail": s.detail}
            for s in r.steps
        ],
    }


def to_markdown(r: DrillResult) -> str:
    d = to_dict(r)
    lines = [
        "# DR drill report",
        "",
        f"**Result: {d['result']}** — failover to `{r.new_primary}`",
        "",
        "| Measure | Value |",
        "|---|---|",
        f"| RTO (kill primary → first acknowledged write) | {_fmt(r.rto_seconds)} |",
        f"| RPO (acknowledged writes lost) | {r.rpo.transactions} "
        f"of {r.rpo.acknowledged_before_outage} |",
        f"| RPO window | {_fmt(r.rpo.seconds)} |",
        f"| Writes acknowledged / failed | {r.writes_ok} / {r.writes_failed} |",
        f"| Standby lag before outage | {r.standby_before['replay_lag_bytes']} bytes |",
        f"| Writes lost after failover | {len(r.lost_after_failover)} |",
        "",
        "## Timeline",
        "",
        "| Step | Time (UTC) | +s from outage | Detail |",
        "|---|---|---|---|",
    ]
    for s in r.steps:
        rel = "" if s.seconds_from_outage is None else f"{s.seconds_from_outage:.3f}"
        lines.append(f"| {s.name} | {s.at.strftime('%H:%M:%S.%f')[:-3]} | {rel} | {s.detail} |")
    lines.append("")
    return "\n".join(lines)


def write_reports(r: DrillResult, out_dir: str | Path) -> tuple[Path, Path]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    jp, mp = out / "drill-report.json", out / "drill-report.md"
    jp.write_text(json.dumps(to_dict(r), indent=2) + "\n")
    mp.write_text(to_markdown(r))
    return jp, mp
