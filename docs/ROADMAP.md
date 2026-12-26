# Roadmap

Target completion: 2026-12-28 (IST)

- [ ] Docker Compose primary + streaming standby (replication user, base backup, health checks)
- [ ] Synthetic app workload: small `payments` table and a writer that inserts with sequence numbers
- [ ] Replication checks: standby in recovery, replay lag in bytes and seconds
- [ ] Failover steps: stop primary, promote standby, wait until it accepts writes
- [ ] Repoint the app (connection target file) and verify writes on the new primary
- [ ] RTO/RPO measurement and a JSON + Markdown drill report
- [ ] CLI (`drdrill run`, `drdrill status`, `drdrill reset`) with unit tests for timing and report logic
- [ ] GitHub Actions CI: unit tests plus the full drill against the Compose stack
- [ ] README: quick start, sample report from a real run, layout, design notes
