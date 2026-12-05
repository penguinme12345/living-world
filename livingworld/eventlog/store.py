"""SQLite event store: the objective truth of a world (D-03).

Append-only. One row per event plus child rows for actors and causes. Dates are not stored:
they are rebuilt on read from ``turn`` and the world's ``first_year`` (kept in ``meta``).
Read-time ``text`` is never stored. WAL mode lets a read-only connection in another process
follow a running world.
"""

from __future__ import annotations

import hashlib
import sqlite3
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import Final

from livingworld.contracts import (
    ActorRef,
    EntityRef,
    EventPage,
    EventRecord,
    GameDate,
    Summary,
    dumps,
    loads,
)

EVENTLOG_SCHEMA_VERSION: Final = 1
MAX_PAGE: Final = 5000

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY,
  turn INTEGER NOT NULL,
  type TEXT NOT NULL,
  system TEXT NOT NULL,
  place_kind TEXT,
  place_id INTEGER,
  details TEXT NOT NULL,
  summary_key TEXT,
  summary_params TEXT,
  visibility TEXT NOT NULL DEFAULT 'public'
);
CREATE TABLE IF NOT EXISTS event_actors (
  event_id INTEGER NOT NULL, idx INTEGER NOT NULL, kind TEXT NOT NULL,
  entity_id INTEGER NOT NULL, role TEXT NOT NULL, PRIMARY KEY (event_id, idx)
);
CREATE TABLE IF NOT EXISTS event_causes (
  event_id INTEGER NOT NULL, idx INTEGER NOT NULL, cause_id INTEGER NOT NULL,
  PRIMARY KEY (event_id, idx)
);
CREATE INDEX IF NOT EXISTS events_turn ON events(turn);
CREATE INDEX IF NOT EXISTS events_type ON events(type);
CREATE INDEX IF NOT EXISTS events_place ON events(place_kind, place_id);
CREATE INDEX IF NOT EXISTS actors_entity ON event_actors(kind, entity_id);
CREATE INDEX IF NOT EXISTS causes_cause ON event_causes(cause_id);
"""

_COLS = "id, turn, type, system, place_kind, place_id, details, summary_key, summary_params, " \
        "visibility"  # fmt: skip


class EventStoreError(RuntimeError):
    pass


class EventStore:
    def __init__(self, conn: sqlite3.Connection, *, readonly: bool) -> None:
        self._conn = conn
        self.readonly = readonly
        self.meta = dict(conn.execute("SELECT key, value FROM meta").fetchall())
        if int(self.meta.get("schema_version", "0")) != EVENTLOG_SCHEMA_VERSION:
            raise EventStoreError(
                f"event log schema {self.meta.get('schema_version')!r} is not "
                f"{EVENTLOG_SCHEMA_VERSION}"
            )
        self.first_year = int(self.meta["first_year"])
        self.world_id = self.meta["world_id"]

    # ---- opening -------------------------------------------------------------------------

    @classmethod
    def create(cls, path: Path | None, meta: Mapping[str, str]) -> EventStore:
        """New store at ``path`` (``None`` = in memory). ``meta`` needs world_id, first_year."""
        if path is not None and path.exists():
            raise EventStoreError(f"{path} already exists")
        conn = sqlite3.connect(":memory:" if path is None else str(path))
        if path is not None:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
        conn.executescript(_SCHEMA)
        rows = {"schema_version": str(EVENTLOG_SCHEMA_VERSION), **dict(meta)}
        for key in ("world_id", "first_year"):
            if key not in rows:
                raise EventStoreError(f"meta needs {key!r}")
        with conn:
            conn.executemany("INSERT INTO meta (key, value) VALUES (?, ?)", sorted(rows.items()))
        return cls(conn, readonly=False)

    @classmethod
    def open(cls, path: Path, *, readonly: bool = False) -> EventStore:
        if not path.exists():
            raise EventStoreError(f"{path} does not exist")
        if readonly:
            conn = sqlite3.connect(f"file:{path.resolve().as_posix()}?mode=ro", uri=True)
        else:
            conn = sqlite3.connect(str(path))
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
        return cls(conn, readonly=readonly)

    def close(self) -> None:
        self._conn.close()

    def checkpoint(self) -> None:
        """Make every committed event durable in the main database file before a save
        commits (``PRAGMA wal_checkpoint(FULL)``, which syncs). No-op in memory."""
        if self.readonly:
            raise EventStoreError("store is read-only")
        self._conn.execute("PRAGMA wal_checkpoint(FULL)").fetchall()

    def backup_to(self, path: Path) -> None:
        dest = sqlite3.connect(str(path))
        try:
            self._conn.backup(dest)
        finally:
            dest.close()

    # ---- writing -------------------------------------------------------------------------

    def append(self, records: Sequence[EventRecord]) -> None:
        """Append records in one transaction. Ids must continue the log contiguously."""
        if not records:
            return
        if self.readonly:
            raise EventStoreError("store is read-only")
        expected = self.last_id() + 1
        if records[0].id != expected:
            raise EventStoreError(f"next event id must be {expected}, got {records[0].id}")
        events, actors, causes = [], [], []
        prev = expected - 1
        for r in records:
            if r.id != prev + 1:
                raise EventStoreError(f"event ids must be contiguous ({prev} then {r.id})")
            if r.text is not None:
                raise EventStoreError(f"event {r.id}: text is read-time only, never stored")
            prev = r.id
            events.append(
                (
                    r.id,
                    r.turn,
                    r.type,
                    r.system,
                    None if r.place is None else r.place.kind,
                    None if r.place is None else r.place.id,
                    dumps(r.details),
                    None if r.summary is None else r.summary.key,
                    None if r.summary is None else dumps(r.summary.params),
                    r.visibility,
                )
            )
            actors.extend((r.id, i, a.kind, a.id, a.role) for i, a in enumerate(r.actors))
            causes.extend((r.id, i, c) for i, c in enumerate(r.caused_by))
        with self._conn:
            self._conn.executemany(f"INSERT INTO events ({_COLS}) VALUES (?,?,?,?,?,?,?,?,?,?)",
                                   events)  # fmt: skip
            self._conn.executemany("INSERT INTO event_actors VALUES (?,?,?,?,?)", actors)
            self._conn.executemany("INSERT INTO event_causes VALUES (?,?,?)", causes)

    def truncate_after(self, event_id: int) -> int:
        """Delete every event with id > event_id. Returns how many were removed."""
        if self.readonly:
            raise EventStoreError("store is read-only")
        with self._conn:
            n = self._conn.execute("DELETE FROM events WHERE id > ?", (event_id,)).rowcount
            self._conn.execute("DELETE FROM event_actors WHERE event_id > ?", (event_id,))
            self._conn.execute("DELETE FROM event_causes WHERE event_id > ?", (event_id,))
        return n

    # ---- reading -------------------------------------------------------------------------

    def last_id(self) -> int:
        row = self._conn.execute("SELECT MAX(id) FROM events").fetchone()
        return int(row[0] or 0)

    def secret_ids(self, after_id: int = 0) -> list[int]:
        """Ids of secret events with id > ``after_id``, ascending."""
        rows = self._conn.execute(
            "SELECT id FROM events WHERE id > ? AND visibility = 'secret' ORDER BY id",
            (int(after_id),),
        )
        return [int(r[0]) for r in rows]

    def count(self) -> int:
        return int(self._conn.execute("SELECT COUNT(*) FROM events").fetchone()[0])

    def get(self, event_id: int) -> EventRecord | None:
        rows = self._conn.execute(f"SELECT {_COLS} FROM events WHERE id = ?", (event_id,))
        found = self._build(rows.fetchall())
        return found[0] if found else None

    def page(
        self,
        after_id: int = 0,
        limit: int = 500,
        *,
        types: Sequence[str] | None = None,
        type_prefix: str | None = None,
        place: EntityRef | None = None,
        actor: EntityRef | None = None,
        exclude_types: Sequence[str] | None = None,
        public_only: bool = False,
    ) -> EventPage:
        """Events with id > after_id, ascending. ``next_after_id`` is set while more remain."""
        limit = max(1, min(int(limit), MAX_PAGE))
        where = ["id > ?"]
        args: list[object] = [int(after_id)]
        if public_only:
            where.append("visibility = 'public'")
        if types:
            where.append(f"type IN ({','.join('?' * len(types))})")
            args.extend(types)
        if exclude_types:
            where.append(f"type NOT IN ({','.join('?' * len(exclude_types))})")
            args.extend(exclude_types)
        if type_prefix:
            where.append("substr(type, 1, ?) = ?")
            args.extend([len(type_prefix), type_prefix])
        if place is not None:
            where.append("place_kind = ? AND place_id = ?")
            args.extend([place.kind, place.id])
        if actor is not None:
            where.append(
                "id IN (SELECT event_id FROM event_actors WHERE kind = ? AND entity_id = ?)"
            )
            args.extend([actor.kind, actor.id])
        sql = f"SELECT {_COLS} FROM events WHERE {' AND '.join(where)} ORDER BY id LIMIT ?"
        rows = self._conn.execute(sql, [*args, limit + 1]).fetchall()
        more = len(rows) > limit
        records = self._build(rows[:limit])
        next_after = records[-1].id if (more and records) else None
        return EventPage(world_id=self.world_id, events=records, next_after_id=next_after)

    def latest(
        self,
        limit: int = 50,
        *,
        place: EntityRef | None = None,
        actor: EntityRef | None = None,
        type_prefix: str | None = None,
        exclude_types: Sequence[str] | None = None,
        public_only: bool = False,
    ) -> list[EventRecord]:
        """The newest ``limit`` events, newest first, optionally only those at ``place`` or
        involving ``actor``, of a type prefix, or not of ``exclude_types``."""
        limit = max(1, min(int(limit), MAX_PAGE))
        where: list[str] = ["visibility = 'public'"] if public_only else []
        args: list[object] = []
        if place is not None:
            where.append("place_kind = ? AND place_id = ?")
            args.extend([place.kind, place.id])
        if actor is not None:
            where.append(
                "id IN (SELECT event_id FROM event_actors WHERE kind = ? AND entity_id = ?)"
            )
            args.extend([actor.kind, actor.id])
        if type_prefix:
            where.append("substr(type, 1, ?) = ?")
            args.extend([len(type_prefix), type_prefix])
        if exclude_types:
            where.append(f"type NOT IN ({','.join('?' * len(exclude_types))})")
            args.extend(exclude_types)
        clause = f" WHERE {' AND '.join(where)}" if where else ""
        sql = f"SELECT {_COLS} FROM events{clause} ORDER BY id DESC LIMIT ?"
        records = self._build(self._conn.execute(sql, [*args, limit]).fetchall())
        return sorted(records, key=lambda r: -r.id)

    def causes(self, event_id: int) -> list[EventRecord]:
        rec = self.get(event_id)
        if rec is None:
            return []
        return [r for c in rec.caused_by if (r := self.get(c)) is not None]

    def effects(self, event_id: int) -> list[EventRecord]:
        ids = [
            row[0]
            for row in self._conn.execute(
                "SELECT DISTINCT event_id FROM event_causes WHERE cause_id = ? ORDER BY event_id",
                (event_id,),
            )
        ]
        return [r for i in ids if (r := self.get(i)) is not None]

    def counts_by_type(self) -> dict[str, int]:
        rows = self._conn.execute("SELECT type, COUNT(*) FROM events GROUP BY type ORDER BY type")
        return {t: int(n) for t, n in rows}

    def iter_all(self, batch: int = 2000) -> Iterator[EventRecord]:
        after = 0
        while True:
            rows = self._conn.execute(
                f"SELECT {_COLS} FROM events WHERE id > ? ORDER BY id LIMIT ?", (after, batch)
            ).fetchall()
            if not rows:
                return
            records = self._build(rows)
            yield from records
            after = records[-1].id

    def digest(self) -> str:
        """sha256 over the canonical JSON of every record in id order."""
        h = hashlib.sha256()
        for r in self.iter_all():
            h.update(dumps(r.to_dict()).encode("utf-8"))
            h.update(b"\n")
        return h.hexdigest()

    # ---- row -> record -------------------------------------------------------------------

    def _build(self, rows: list[tuple]) -> list[EventRecord]:  # type: ignore[type-arg]
        if not rows:
            return []
        ids = [r[0] for r in rows]
        actors: dict[int, list[ActorRef]] = {}
        causes: dict[int, list[int]] = {}
        for clause, args in _id_clauses(ids):
            for eid, _idx, kind, ent, role in self._conn.execute(
                "SELECT event_id, idx, kind, entity_id, role FROM event_actors "
                f"WHERE {clause} ORDER BY event_id, idx",
                args,
            ):
                actors.setdefault(eid, []).append(ActorRef(kind=kind, id=ent, role=role))
            for eid, _idx, cause in self._conn.execute(
                f"SELECT event_id, idx, cause_id FROM event_causes WHERE {clause} "
                "ORDER BY event_id, idx",
                args,
            ):
                causes.setdefault(eid, []).append(cause)
        out = []
        for eid, turn, type_, system, pk, pid, details, skey, sparams, vis in rows:
            out.append(
                EventRecord(
                    id=eid,
                    turn=turn,
                    date=GameDate.from_turn(turn, first_year=self.first_year),
                    type=type_,
                    system=system,
                    actors=actors.get(eid, []),
                    place=None if pk is None else EntityRef(kind=pk, id=pid),
                    details=loads(details),
                    caused_by=causes.get(eid, []),
                    summary=None if skey is None else Summary(key=skey, params=loads(sparams)),
                    visibility=vis,
                )
            )
        return out


def _id_clauses(ids: list[int]) -> Iterator[tuple[str, list[int]]]:
    """SQL filters on event_id covering ``ids``: one BETWEEN for a contiguous run, else IN
    chunks (SQLite's default variable limit is 999)."""
    lo, hi = min(ids), max(ids)
    if hi - lo + 1 == len(ids):
        yield "event_id BETWEEN ? AND ?", [lo, hi]
        return
    for i in range(0, len(ids), 900):
        chunk = ids[i : i + 900]
        yield f"event_id IN ({','.join('?' * len(chunk))})", chunk
