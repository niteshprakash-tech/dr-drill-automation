"""Database endpoints and the application's connection target file.

The "application" in this drill does not hard-code its database host. It
reads a small JSON target file before each connection, so repointing the
app after failover is one atomic file write — the same idea as flipping a
DNS alias or a connection-pool config in a real data centre.
"""
from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path


@dataclass(frozen=True)
class Endpoint:
    name: str
    host: str
    port: int
    user: str = "drdrill"
    password: str = "drdrill"
    dbname: str = "drdrill"

    def conninfo(self, connect_timeout: int = 2) -> str:
        return (
            f"host={self.host} port={self.port} user={self.user} "
            f"password={self.password} dbname={self.dbname} "
            f"connect_timeout={connect_timeout}"
        )


# Defaults match compose/docker-compose.yml host ports.
DEFAULT_PRIMARY = Endpoint("primary", "localhost", 54321)
DEFAULT_STANDBY = Endpoint("standby", "localhost", 54322)


def write_target(path: str | os.PathLike, endpoint: Endpoint) -> None:
    """Atomically point the application at ``endpoint``.

    Written to a temp file in the same directory and renamed, so a reader
    never sees a half-written file.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".target-")
    with os.fdopen(fd, "w") as fh:
        json.dump(asdict(endpoint), fh, indent=2)
    os.replace(tmp, path)


def read_target(path: str | os.PathLike) -> Endpoint:
    data = json.loads(Path(path).read_text())
    return Endpoint(**data)
