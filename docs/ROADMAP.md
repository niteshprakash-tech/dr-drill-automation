# Roadmap

Target completion: 2026-12-28 (IST)

- [x] Docker Compose primary + streaming standby (replication user, base backup, health checks)
- [x] Synthetic app workload: small `payments` table and a writer that inserts with sequence numbers
- [x] Replication checks: standby in recovery, replay lag in bytes and seconds
- [x] Failover steps: stop primary, promote standby, wait until it accepts writes
- [x] Repoint the app (connection target file) and verify writes on the new primary
- [x] RTO/RPO measurement and a JSON + Markdown drill report
- [x] CLI (`drdrill run`, `drdrill status`, `drdrill reset`) with unit tests for timing and report logic
- [x] GitHub Actions CI: unit tests plus the full drill against the Compose stack
- [x] README: quick start, sample report from a real run, layout, design notes

Status: complete
