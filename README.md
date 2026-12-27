# dr-drill-automation

A small, reproducible disaster-recovery drill for PostgreSQL. Docker Compose
runs a primary and a streaming-replication standby. One command, `drdrill run`,
starts a synthetic payments writer, kills the primary with SIGKILL, promotes the
standby, repoints the application and checks that writes succeed on the new
primary. It then reports the measured **RTO** (seconds from the kill to the
first acknowledged write on the new primary) and **RPO** (acknowledged payments
that never reached the standby). GitHub Actions runs the whole drill on every
push and fails the build if RTO goes over 30 seconds. Everything runs locally
in containers with synthetic data. Nothing here touches a real bank system.

## Quick start

Requirements: Docker with Compose v2, Python 3.10+.

```bash
git clone https://github.com/niteshprakash-tech/dr-drill-automation
cd dr-drill-automation
pip install -e ".[test]"

docker compose -f compose/docker-compose.yml up -d --wait   # primary :54321, standby :54322
drdrill status                  # both nodes up, standby streaming
drdrill run --max-rto 30        # the drill; writes reports/drill-report.{json,md}
drdrill status                  # old primary down, standby is now primary
drdrill reset                   # rebuild both nodes before the next drill
```

Exit codes from `drdrill run`: `0` pass, `1` the drill ran but missed an
objective (`--max-rto SECONDS`, `--max-lost TXNS`), `2` the drill could not run
(for example, the standby was not streaming).

## Sample output

This is from a real CI run (GitHub Actions, `ubuntu-24.04`, PostgreSQL 16
containers, 27 Dec 2026).

`drdrill status` before the drill:

```
node        port  state role     lag
----------------------------------------
primary    54321  up    primary  -
standby    54322  up    standby  0 B
app target: not set
```

`drdrill run --max-rto 30`:

```
# DR drill report

**Result: PASS** — failover to `standby`

| Measure | Value |
|---|---|
| RTO (kill primary → first acknowledged write) | 0.374 s |
| RPO (acknowledged writes lost) | 0 of 111 |
| RPO window | 0.000 s |
| Writes acknowledged / failed | 184 / 12 |
| Standby lag before outage | 0 bytes |
| Writes lost after failover | 0 |

## Timeline

| Step | Time (UTC) | +s from outage | Detail |
|---|---|---|---|
| drill started | 10:52:08.596 |  |  |
| standby checked | 10:52:11.637 |  | in_recovery=True, lag_bytes=0 |
| primary killed | 10:52:11.637 | 0.000 |  |
| primary confirmed down | 10:52:11.878 | 0.241 |  |
| standby promoted | 10:52:11.985 | 0.349 |  |
| new primary accepts writes | 10:52:11.997 | 0.360 |  |
| app repointed | 10:52:11.997 | 0.360 | run/app-target.json |
| writer stopped | 10:52:14.004 | 2.367 |  |
```

`drdrill status` after the drill:

```
node        port  state role     lag
----------------------------------------
primary    54321  down  -        -
standby    54322  up    primary  -
app target: standby (localhost:54322)
```

The 12 failed writes are the attempts the writer made while no database was
accepting writes. They were never acknowledged, so they don't count as data loss.
The sub-second RTO comes from a scripted failover on one machine. In a real
data centre, most of the recovery time goes on detecting the failure and
deciding to fail over, and this drill does not model that part.

## Project layout

```
compose/
  docker-compose.yml       primary + standby (postgres:16), health checks, host ports 54321/54322
  primary-init.sh          replication user, pg_hba entry, physical replication slot
  standby-entrypoint.sh    first start: pg_basebackup -R from the primary, then run as hot standby
src/drdrill/
  endpoints.py             Endpoint dataclass; the app's JSON target file, written atomically
  workload.py              payments table; Writer inserts one row per transaction with a sequence number
  replication.py           pg_is_in_recovery, receive/replay LSN, lag in bytes and seconds
  failover.py              Compose backend (SIGKILL), wait-until-down, pg_promote(), wait-until-writable
  metrics.py               RTO and RPO from the writer's record of acknowledged writes
  drill.py                 the end-to-end drill and its timeline of steps
  report.py                JSON and Markdown reports
  cli.py                   drdrill run | status | reset, objectives and exit codes
  localcluster.py          pg_ctl primary + standby in a temp dir, used by the integration tests
tests/                     unit tests plus integration tests against real local clusters
.github/workflows/ci.yml   job 1: pytest; job 2: the full drill against the Compose stack
docs/ROADMAP.md            build plan
```

## Design notes

- **The writer measures RTO and RPO.** Every insert carries a client-side
  sequence number, and the writer records which ones got a successful COMMIT.
  After the failover, the drill compares that set with the rows on the new
  primary. An acknowledged payment that is missing there is lost, which gives
  the RPO as an exact count rather than an estimate from lag figures.
- **RTO counts only writes on the new primary.** A write the old primary
  acknowledged in the few milliseconds before SIGKILL took effect would
  otherwise count as "recovered" and make the RTO look close to zero.
- **The RPO cut-off is the moment the primary was confirmed down.** Any write
  acknowledged before then and missing afterwards is a loss.
- **SIGKILL, not a clean stop.** A clean shutdown lets the primary flush WAL
  to the standby, which hides the data-loss case the drill is meant to measure.
- **Replication is asynchronous.** RPO was 0 in the sample run because the
  standby had 0 bytes of lag when the primary was killed. Under a heavier load
  it can be non-zero, and that is the number the report exists to show.
  Synchronous replication (`synchronous_standby_names`) would make it 0 at the
  cost of slower commits.
- **Repointing is one atomic file write.** The application reads
  `run/app-target.json` before each connection, so switching it over works
  like flipping a DNS alias or a connection-pool setting.
- **Two backends, one drill.** Only stopping and starting nodes depends on
  where the databases run. `ComposeBackend` drives Docker. `LocalCluster`
  drives `pg_ctl`, so the integration tests can run a real failover without
  Docker. Promotion uses `pg_promote()` in SQL in both cases.
- **Out of scope:** automatic failure detection (Patroni, repmgr), fencing the
  old primary, and rebuilding it as a standby (`pg_rewind`). `drdrill status`
  warns if both nodes report as writable (split brain).

## Running the tests

```bash
pip install -e ".[test]"
pytest -v
```

There are 37 test cases. The unit tests cover RTO/RPO calculation, step
timing, reports, the CLI's objectives, exit codes and status output, and the
target file. The integration tests (replication lag, promotion, the writer, a
full drill) start real PostgreSQL clusters with `pg_ctl`. They need the
PostgreSQL server binaries installed (`apt-get install postgresql`), and they
are skipped when run as root because PostgreSQL refuses to start as root. CI
runs all of them, then runs the full Compose drill.

## Why I built it

At Punjab National Bank I supported RTGS/NEFT and Finacle on Oracle, where DR
drills were run to a plan and judged on RTO and RPO. This project is a
small, open version of that exercise on PostgreSQL. It measures the two
numbers from the application's point of view instead of reading them off a
checklist.

## License

MIT, see [LICENSE](LICENSE).
