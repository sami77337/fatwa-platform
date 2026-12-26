"""Dev-only bounded synthetic vector byte persistence; not an application index."""

import hashlib
import json
import math
import re
import sqlite3
import struct
from contextlib import closing

_ID = re.compile(r"[A-Za-z0-9._-]{1,40}\Z")


def _metadata(meta):
    if (
        set(meta) != {"model", "revision", "dimension", "fixture_sha256"}
        or not all(
            isinstance(meta[k], str) and 0 < len(meta[k]) <= 128 for k in ("model", "revision")
        )
        or type(meta["dimension"]) is not int
        or not 1 <= meta["dimension"] <= 1024
        or not re.fullmatch(r"[a-f0-9]{64}", meta["fixture_sha256"])
    ):
        raise ValueError("invalid metadata")
    return json.dumps(meta, sort_keys=True, separators=(",", ":"))


def _pack(meta, docs):
    if not 1 <= len(docs) <= 64:
        raise ValueError("invalid vector count")
    rows = []
    for key, vector in docs.items():
        if (
            not isinstance(key, str)
            or not _ID.fullmatch(key)
            or len(vector) != meta["dimension"]
            or not all(math.isfinite(x) for x in vector)
            or not math.isclose(math.fsum(x * x for x in vector), 1.0, abs_tol=1e-6, rel_tol=0)
        ):
            raise ValueError("invalid vector")
        rows.append((key, struct.pack(f"<{len(vector)}d", *vector)))
    return sorted(rows)


def _fingerprint(rows):
    digest = hashlib.sha256()
    for key, blob in rows:
        digest.update(key.encode("ascii") + b"\0" + blob)
    return digest.hexdigest()


def write_index(path, meta, docs):
    """Create a new SQLite file; never overwrite an existing experiment."""
    metadata = _metadata(meta)
    rows = _pack(meta, docs)
    with path.open("xb"):
        pass
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute("CREATE TABLE metadata (value TEXT, fingerprint TEXT)")
        connection.execute("CREATE TABLE docs (id TEXT PRIMARY KEY, vec BLOB NOT NULL)")
        connection.execute("INSERT INTO metadata VALUES (?, ?)", (metadata, _fingerprint(rows)))
        connection.executemany("INSERT INTO docs VALUES (?, ?)", rows)


def read_index(path, meta):
    """Return exact persisted binary64 rows after metadata and byte checks."""
    metadata = _metadata(meta)
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as connection:
        stored = connection.execute("SELECT value, fingerprint FROM metadata").fetchall()
        rows = connection.execute("SELECT id, vec FROM docs ORDER BY id LIMIT 65").fetchall()
    if len(stored) != 1 or stored[0] != (metadata, _fingerprint(rows)):
        raise ValueError("index metadata or payload mismatch")
    dimension = meta["dimension"]
    if any(len(blob) != 8 * dimension for _, blob in rows):
        raise ValueError("invalid vector byte length")
    docs = {key: struct.unpack(f"<{dimension}d", blob) for key, blob in rows}
    if _pack(meta, docs) != rows:
        raise ValueError("invalid stored vector")
    return docs
