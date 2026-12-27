#!/bin/bash
# Standby bootstrap: on first start, take a base backup from the primary
# (-R writes standby.signal and primary_conninfo), then run postgres as a
# hot standby streaming from the 'standby_slot' replication slot.
set -euo pipefail

PGDATA=/var/lib/postgresql/data
export PGPASSWORD="$REPLICATION_PASSWORD"

if [ ! -s "$PGDATA/PG_VERSION" ]; then
  echo "standby: taking base backup from primary"
  mkdir -p "$PGDATA"
  chown postgres:postgres "$PGDATA"
  chmod 700 "$PGDATA"
  until gosu postgres pg_basebackup -h primary -p 5432 -U "$REPLICATION_USER" \
        -D "$PGDATA" -X stream -S standby_slot -R -P --checkpoint=fast; do
    echo "standby: primary not ready yet, retrying in 2s"
    sleep 2
  done
fi

exec gosu postgres postgres -c hot_standby=on -c listen_addresses='*'
