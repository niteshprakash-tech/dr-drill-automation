# dr-drill-automation

> Work in progress — see [docs/ROADMAP.md](docs/ROADMAP.md).

A small, reproducible disaster-recovery drill for PostgreSQL. Docker Compose
runs a primary and a streaming-replication standby; a Python script runs the
drill end to end — write a marker on the primary, stop the primary, promote
the standby, repoint the application, verify that writes succeed — and reports
the measured **RTO** (time from outage to the first successful write) and
**RPO** (committed transactions that did not reach the standby). CI runs the
drill on every push.

Everything runs locally in containers with synthetic data; nothing here
touches a real bank system.
