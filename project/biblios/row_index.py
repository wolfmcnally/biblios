"""Replayable indexing of current rows, independent of file revisions.

Castle owns every wakeup. The private work table retains a live row identity
and compact proof, never cell text. Publication records its expected proof
before committing to Palace, so a crash can be resolved by reading back.
"""

from __future__ import annotations

import hashlib
import json
import math
import threading
import time
from collections import deque
from collections.abc import Callable
from contextlib import ExitStack, contextmanager
from dataclasses import astuple, dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Literal

import sqlite_vec
from castle import tables as source
from castle.namespace import NamespaceError
from palace.index import (
    EmbeddingRepresentation,
    call_scope,
    commit_plan,
    plan_text_source,
    with_embedding_inputs,
)
from palace.index import IndexError as PalaceIndexError
from palace.index.embedder import Embedder
from palace.index.embedder_config import identity_for, load_embedder_config
from palace.index.file_vectors import committed_input_digest
from palace.index.representation import has_input_evidence, parse_representation
from palace.rerank import RerankStatus
from palace.writer_lock import WriterLockTimeout, writer_lock

from biblios import cleanup
from biblios.control import CallControl, ConsumerError, provider_outcome
from biblios.pipeline import literal_inputs
from biblios.progress import EMBED_SLICE, indexed_path_exists, read_only_index, store_built

if TYPE_CHECKING:
    from biblios.shelf import Shelf
    from biblios.tables import RowReceipt, TableAccess


def path(tid: str, key: str) -> str:
    return f"rows/{tid}/{key}"


def is_row_path(logical_path: str | None) -> bool:
    return logical_path is not None and logical_path.startswith("rows/")


def install(shelf: Shelf) -> None:
    if shelf._table_store:
        return
    with cleanup.ledger(shelf.root, write=True) as db:
        db.executescript("""
            BEGIN IMMEDIATE;
            CREATE TABLE row_erase(operation TEXT PRIMARY KEY,tid TEXT,key TEXT,token TEXT);
            CREATE TABLE row_cursor(
                tid TEXT PRIMARY KEY,generation TEXT,schema INTEGER,through INTEGER
            );
            CREATE TABLE row_state(
                tid TEXT,key TEXT,rid TEXT,version INTEGER,schema INTEGER,seq INTEGER,
                since INTEGER,state TEXT,proof TEXT,dirty INTEGER,failure TEXT,
                uncertain INTEGER,PRIMARY KEY(tid,key)
            ) WITHOUT ROWID;
            CREATE INDEX row_pending ON row_state(tid,since,seq,state) WHERE since IS NOT NULL;
            CREATE INDEX row_failures ON row_state(tid,uncertain,seq) WHERE failure IS NOT NULL;
            CREATE INDEX row_dirty ON row_state(tid,key) WHERE dirty=1;
            CREATE INDEX row_indexed ON row_state(tid,key) WHERE state='indexed';
            CREATE TABLE row_service(stamp TEXT,backoff REAL);
            INSERT INTO row_service VALUES(NULL,0);
        """)
    shelf._table_store = True


def notify(shelf: Shelf, receipt: source.RowReceipt) -> None:
    # Castle committed both the row and its place in the change feed.
    # Discovery advances the index cursor when it can also save the work.
    if receipt.kind in ("update", "select-columns"):
        cleanup.wake(shelf)
    if shelf._row_worker:
        shelf._row_worker.wake()


@dataclass(frozen=True, slots=True)
class TableProgress:
    table_id: str
    sequence: int
    indexed_through: int
    pending: int
    oldest_pending_seconds: float | None
    paused: bool
    last_failure: str | None
    uncertain: int
    retry_after: float | None
    pending_exact: bool = True
    """When false, pending bounds the work awaiting discovery from above."""


@dataclass(frozen=True, slots=True)
class RowWait:
    outcome: Literal["indexed", "retired", "superseded", "failed", "pending"]
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class RowBatch:
    """One bounded pass. Failures and holds remain visible on the affected tables."""

    processed: int
    provider_calls: int
    tables: tuple[TableProgress, ...]


@dataclass(frozen=True, slots=True)
class _Job:
    tid: str
    key: str
    rid: str
    version: int
    schema: int
    seq: int
    since: int | None
    state: str
    proof: str | None
    dirty: int
    failure: str | None
    uncertain: int

    @property
    def path(self) -> str:
        return path(self.tid, self.key)


def _record(db, tid: str, key: str) -> _Job | None:
    row = db.execute("SELECT * FROM row_state WHERE tid=? AND key=?", (tid, key)).fetchone()
    return _Job(*row) if row else None


def _save(db, job: _Job) -> None:
    db.execute("INSERT OR REPLACE INTO row_state VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", astuple(job))


def _catalog(shelf: Shelf) -> list[source.Table]:
    """Use the namespace change feed only for table membership. The owner holds its mutex."""
    if not shelf._table_store:
        return []
    probe = shelf._read("probe", {})
    generation = probe.database_generation
    cached = shelf._table_catalog
    start, ids = (cached[1] + 1, cached[2]) if cached and cached[0] == generation else (0, set())
    if start <= probe.revision:
        ids = ids.copy()
        for change in shelf._changes(start, generation, at_revision=probe.revision):
            if change.entry.kind == "table":
                (ids.add if change.live else ids.discard)(change.entry.entry_id)
        shelf._table_catalog = (generation, probe.revision, ids)
    return [source.get_table(shelf._handle, tid) for tid in sorted(ids)]


def _through(db, table: source.Table) -> int:
    row = db.execute(
        "SELECT generation,schema,through FROM row_cursor WHERE tid=?", (table.table_id,)
    ).fetchone()
    return row[2] if row and row[:2] == (table.generation, table.schema_revision) else 0


def _page(shelf: Shelf, db, table: source.Table, after: int, limit: int) -> tuple[int, list[_Job]]:
    """Bounded peek at the authoritative changes since the durable cursor."""
    tid = table.table_id
    schema = table.schema_revision
    if after >= table.sequence:
        return after, []
    page = source.changes(shelf._handle, tid, generation=table.generation, after=after, limit=limit)
    jobs = []
    for change in page.changes:
        row = change.row
        if row is None:
            # Deletion has its own synchronous release or recovery protocol.
            continue
        old = _record(db, tid, change.key)
        if old and (old.version, old.schema) == (row.version, schema):
            continue
        since = old.since if old and old.since is not None else row.changed_ms
        if old and old.schema != schema and old.since is None:
            since = table.changed_ms
        jobs.append(
            _Job(
                tid,
                change.key,
                row.row_id,
                row.version,
                schema,
                row.sequence,
                since,
                "pending",
                old.proof if old else None,
                int(bool(old and (old.proof or old.dirty))),
                None,
                0,
            )
        )
    return page.through, jobs


def _sync(shelf: Shelf, db, tables: list[source.Table], *, single_page: bool = False) -> None:
    """Commit the cursor and everything it covers in the same transaction."""
    for table in tables:
        after = _through(db, table)
        while after < table.sequence:
            after, jobs = _page(shelf, db, table, after, 16 if single_page else 64)
            for job in jobs:
                _save(db, job)
            db.execute(
                "INSERT OR REPLACE INTO row_cursor VALUES(?,?,?,?)",
                (table.table_id, table.generation, table.schema_revision, after),
            )
            if single_page:
                break


def _discover(shelf: Shelf, control: CallControl) -> None:
    """Queue up to the observed horizon, releasing the source mutex between pages."""
    with cleanup.locked(shelf, control, "index"):
        control.check("index")
        shelf._refuse_if_sealed()
        with cleanup.ledger(shelf.root) as db:
            targets = [t for t in _catalog(shelf) if _through(db, t) < t.sequence]
    for target in targets:
        while True:
            with cleanup.locked(shelf, control, "index"):
                control.check("index")
                shelf._ensure_open()
                try:
                    table = source.get_table(shelf._handle, target.table_id)
                except NamespaceError as error:
                    if error.code != "namespace-entry-missing":
                        raise
                    break
                if (target.generation, target.schema_revision) != (
                    table.generation,
                    table.schema_revision,
                ):
                    break
                with cleanup.ledger(shelf.root, write=True) as db:
                    _sync(shelf, db, [table], single_page=True)
                    if _through(db, table) >= target.sequence:
                        break
            # An immediate reacquire can starve queued readers across many pages.
            time.sleep(0.001)


def _stamp(shelf: Shelf) -> str | None:
    try:
        stat = shelf.chunks_db.stat()
    except FileNotFoundError:
        return None
    return f"{stat.st_dev}:{stat.st_ino}:{getattr(stat, 'st_birthtime_ns', 0)}"


def _service(db) -> tuple[str | None, float]:
    return db.execute("SELECT stamp,backoff FROM row_service").fetchone()


def _lost(shelf: Shelf, db, stamp: str | None) -> bool:
    # A portable sealed image is authenticated by digests. On a writable
    # shelf the filesystem can reuse an inode for a fresh, empty database.
    if shelf.sealed or stamp is None:
        return False
    if stamp != _stamp(shelf):
        return True
    sample = db.execute("SELECT tid,key FROM row_state WHERE state='indexed' LIMIT 1").fetchone()
    if not sample:
        return False
    # One indexed lookup detects a rebuilt empty index. A sweep is still
    # needed to diagnose arbitrary corruption of individual rows.
    if not store_built(shelf):
        return True
    with read_only_index(shelf.chunks_db) as conn:
        return not conn.execute(
            "SELECT 1 FROM chunks WHERE path=? LIMIT 1", (path(*sample),)
        ).fetchone()


def _table_progress(
    shelf: Shelf, db, table: source.Table, sequence: int, *, lost: bool | None = None
) -> TableProgress:
    now = time.time()
    stamp, backoff = _service(db)
    if lost is None:
        lost = _lost(shelf, db, stamp)
    worker = shelf._row_worker
    tid = table.table_id
    after = _through(db, table)
    # Only a small preview is necessary after a missed wakeup. A large
    # import or invalidation needs the discovery worker. Further sequence
    # numbers bound the remaining work from above (edits may coalesce).
    through, changes = _page(shelf, db, table, after, 4) if after < sequence else (after, [])
    unseen = max(0, sequence - through)
    # Count compact queue records, never materialize a table of proofs or
    # fetch their values. Discard previewed keys before overlaying changes.
    pending = "(since IS NOT NULL OR state='indexed')" if lost else "since IS NOT NULL"
    keys = tuple(j.key for j in changes)
    where = f"tid=? AND {pending} AND seq<=?"
    if keys:
        where += " AND key NOT IN (" + ",".join("?" for _ in keys) + ")"
    params = (tid, sequence, *keys)
    flight = shelf._row_flight
    active = flight[1] if flight and flight[0] == tid else ""
    count, first, since, missing = db.execute(
        f"SELECT count(*),min(seq),min(since),max(state='indexed') FROM row_state WHERE {where}",
        params,
    ).fetchone()
    # A new selection never retries old requests. Even before discovery
    # reaches those keys their old failures cannot block this selection.
    failure, uncertain = db.execute(
        f"SELECT failure,sum(uncertain) OVER () FROM row_state WHERE {where} "
        "AND schema=? AND failure IS NOT NULL AND key<>? "
        "ORDER BY uncertain DESC,seq DESC LIMIT 1",
        (*params, table.schema_revision, active),
    ).fetchone() or (None, 0)
    if missing:
        failure = "index-replaced"
    # A later write supersedes this key. An independent later insertion
    # creates no obligation for an earlier column-selection receipt.
    for job in changes:
        if job.seq <= sequence:
            count += 1
            first = job.seq if first is None else min(first, job.seq)
            since = job.since if since is None else min(since, job.since)
    if unseen:
        since = None
        first = through + 1 if first is None else min(first, through + 1)
        count = min(sequence, count + unseen)
    return TableProgress(
        tid,
        sequence,
        first - 1 if first is not None else sequence,
        count,
        None if since is None else max(0.0, now - since / 1000),
        not (worker and worker.running or shelf._row_lock.locked()),
        failure
        or (shelf._row_failure if count else None)
        or (worker.failure if worker and count else None),
        uncertain,
        backoff - now if count and backoff > now else None,
        pending_exact=not unseen,
    )


def progress(shelf: Shelf) -> tuple[TableProgress, ...]:
    if not shelf._table_store:
        return ()
    with shelf._mutex, cleanup.ledger(shelf.root) as db:
        lost = _lost(shelf, db, _service(db)[0])
        return tuple(
            _table_progress(shelf, db, table, table.sequence, lost=lost)
            for table in _catalog(shelf)
        )


def cleanup_count(shelf: Shelf, db) -> int:
    count = db.execute("SELECT count(*) FROM row_state WHERE dirty=1").fetchone()[0]
    # A crash may have missed the first wakeup. A new schema invalidates
    # every previous proof without having to fetch that row's contents.
    for table in _catalog(shelf):
        after = _through(db, table)
        if after >= table.sequence:
            continue
        tid, schema = table.table_id, table.schema_revision
        count += db.execute(
            "SELECT count(*) FROM row_state WHERE tid=? AND dirty=0 "
            "AND proof IS NOT NULL AND schema<>?",
            (tid, schema),
        ).fetchone()[0]
        if not db.execute(
            "SELECT 1 FROM row_state WHERE tid=? AND dirty=0 "
            "AND proof IS NOT NULL AND schema=? LIMIT 1",
            (tid, schema),
        ).fetchone():
            continue
        through, changes = _page(shelf, db, table, after, 4)
        for change in changes:
            if change.dirty:
                old = _record(db, tid, change.key)
                if not old.dirty and old.schema == schema:
                    count += 1
        # Keep discovery active while unexamined changes can hide debt.
        if through < table.sequence:
            count += 1
    return count


def _identity(shelf: Shelf):
    from biblios.binding import local_backend
    from biblios.shelf import require_identity

    local_backend(shelf.palace_store)
    require_identity(shelf)
    return identity_for(load_embedder_config(shelf.palace_store))


def _current(shelf: Shelf, job: _Job) -> tuple[source.Table, source.Row] | None:
    """Use the real source for permission, never the worker's discovery cursor."""
    if shelf._closed:
        return None
    try:
        table = source.get_table(shelf._handle, job.tid)
        if table.schema_revision != job.schema or source.row_key(job.rid) != job.key:
            return None
        row = source.get_row(shelf._handle, job.tid, job.rid, if_version=job.version)
        return table, row
    except NamespaceError as error:
        if error.code in (
            "namespace-entry-missing",
            "namespace-row-missing",
            "namespace-row-conflict",
        ):
            return None
        raise


def _plan(shelf: Shelf, job: _Job, current, identity, root: str | None = None):
    table, row = current
    selected = set(table.searchable)
    fields = []
    for column in table.columns:
        if column.name in selected:
            value = row.values[column.name]
            if value is not None and value.strip():
                # Castle can store NUL. Palace text must not contain it.
                text = value.replace("\x00", "\u2400")
                fields.append(f"{column.name}: {text}")
    if not fields:
        return None
    plan = plan_text_source(
        watch_root=Path(root) if root else shelf.mirror_root.resolve(),
        path=job.path,
        text="\n".join(fields),
    )
    representation = parse_representation(identity.convention)
    if representation is None:
        return plan
    # A logical row has no closing filename, even when it spans several parts.
    return with_embedding_inputs(plan, representation=representation, inputs=literal_inputs(plan))


def _part(identity, chunk_id: str, inputs: str, vector: bytes) -> str:
    # Bind the exact input (including the logical path only for default inputs), model,
    # position and body identity to the vector returned for this part.
    return hashlib.sha256(
        json.dumps(
            [
                identity.provider,
                identity.model,
                identity.dim,
                identity.convention,
                chunk_id,
                inputs,
                hashlib.sha256(vector).hexdigest(),
            ],
            separators=(",", ":"),
        ).encode()
    ).hexdigest()


def _proof(identity, plan, vectors) -> str:
    from biblios.core import _float32, _text_digest

    return json.dumps(
        [
            _part(identity, r.chunk_id, _text_digest(text), _float32(v))
            for r, text, v in zip(plan.rows, plan.embed_inputs, vectors, strict=True)
        ]
    )


def undiscovered(shelf: Shelf, row: source.Row) -> bool:
    """Only under uninterrupted source and index custody, with the original row.

    The cursor must predate this insertion. Every dispatch first saves a job,
    which survives all later versions until disposal. Absence from search
    alone cannot rule out a projection awaiting compaction.
    """
    if row.version != 1 or row.attachments or not shelf.chunks_db.is_file():
        return False
    table = source.get_table(shelf._handle, row.table_id)
    key = source.row_key(row.row_id)
    with cleanup.ledger(shelf.root) as db:
        if _through(db, table) >= row.sequence or _record(db, table.table_id, key):
            return False
    with read_only_index(shelf.chunks_db) as conn:
        return not indexed_path_exists(conn, path(table.table_id, key))


def _confirmed(conn, identity, job: _Job, plan) -> bool:
    """Compare against exact current membership in one local read snapshot.

    No vectors are borrowed across calls. A missing part, altered stored
    vector, different root or unrecorded extra part invalidates the proof.
    """
    from biblios.core import _text_digest

    if plan is None:
        return not indexed_path_exists(conn, job.path)
    if not job.proof or conn.execute(
        "SELECT watch_root,kind,file_hash FROM files WHERE path=?", (job.path,)
    ).fetchall() != [(plan.watch_root, "text", plan.file_row.file_hash)]:
        return False
    supplied = parse_representation(identity.convention) is not None
    if supplied and not has_input_evidence(conn):
        return False
    parts = []
    rows = conn.execute(
        "SELECT watch_root,chunk_id,section_index,window_index,body,body_hash,heading,kind,"
        "(SELECT embedding FROM chunks_vec v WHERE v.chunk_id=c.chunk_id) "
        "FROM chunks c WHERE c.path=? ORDER BY section_index,window_index,chunk_id",
        (job.path,),
    )
    for i, stored in enumerate(rows):
        if i >= len(plan.rows):
            return False
        row = plan.rows[i]
        if stored[:-1] != (
            plan.watch_root,
            row.chunk_id,
            row.section_index,
            row.window_index,
            row.body,
            row.body_hash,
            None,
            "text",
        ) or not isinstance(stored[-1], bytes):
            return False
        digest = _text_digest(plan.embed_inputs[i])
        if supplied:
            try:
                recorded = committed_input_digest(
                    conn,
                    chunk_id=row.chunk_id,
                    path=job.path,
                    heading=None,
                    body=row.body,
                    supplied=True,
                )
            except PalaceIndexError:
                return False
            if recorded != digest:
                return False
        parts.append(_part(identity, row.chunk_id, digest, stored[-1]))
    return len(parts) == len(plan.rows) and json.dumps(parts) == job.proof


@contextmanager
def _snapshot(shelf: Shelf):
    with read_only_index(shelf.chunks_db) as conn:
        conn.enable_load_extension(True)
        sqlite_vec.load(conn)
        conn.enable_load_extension(False)
        conn.execute("BEGIN")
        yield conn


def _settled(job: _Job, indexed: bool) -> _Job:
    return replace(
        job,
        state="indexed" if indexed else "retired",
        since=None,
        failure=None,
        uncertain=0,
        proof=job.proof if indexed else None,
    )


def _acknowledge(shelf: Shelf, job: _Job, *, indexed: bool) -> None:
    with cleanup.ledger(shelf.root, write=True) as db:
        _save(db, _settled(job, indexed))


def prune(shelf: Shelf, limit: int) -> None:
    """Reclaim withdrawn text even without providers or a running row worker.

    Dirty is separate from pending. An intervening publication of the new
    version may have superseded the old path but still owes compaction.
    """
    from biblios import history

    with cleanup.ledger(shelf.root, write=True) as db:
        tables = _catalog(shelf)
        _sync(shelf, db, tables, single_page=True)
        discovering = {t.table_id for t in tables if _through(db, t) < t.sequence}
        jobs = [
            _Job(*row)
            for row in db.execute("SELECT * FROM row_state WHERE dirty=1 LIMIT ?", (limit,))
        ]
    if not jobs:
        return
    cleanup._local(shelf, exclusive=True)
    drop = []
    saved = []
    identity = _identity(shelf)
    with ExitStack() as stack:
        conn = stack.enter_context(_snapshot(shelf)) if store_built(shelf) else None
        for job in jobs:
            current = _current(shelf, job)
            if not current:
                if job.tid in discovering:
                    continue
                raise cleanup._recovery()
            plan = _plan(shelf, job, current, identity)
            if conn and _confirmed(conn, identity, job, plan):
                job = _settled(job, plan is not None)
            else:
                drop.append(job.path)
                job = replace(job, proof=None)
                if plan is None:
                    job = _settled(job, False)
                elif job.state in ("indexed", "prepared"):
                    job = replace(job, state="pending", since=job.since or current[1].changed_ms)
            saved.append(replace(job, dirty=0))
    if not saved:
        return
    history._retire_index(shelf.local_binding(), [], rows=drop)
    (shelf.palace_store / "consumer-readable.json").unlink(missing_ok=True)
    with cleanup.ledger(shelf.root, write=True) as db:
        for job in saved:
            _save(db, job)


def _prepare(shelf: Shelf, identity, control: CallControl, *, sweep: bool) -> None:
    """Rebuild missing coverage. Called with the index writer held."""
    from biblios import core

    with (
        core._open_index(shelf, shelf.palace_store, identity) as conn,
        cleanup.locked(shelf, control, "index"),
    ):
        control.check("index")
        shelf._refuse_if_sealed()
        root = str(shelf.mirror_root.resolve())
        if conn.execute("SELECT 1 FROM files WHERE watch_root<>? LIMIT 1", (root,)).fetchone():
            raise ConsumerError("index-root-moved", stage="index")
        from biblios.derived import DERIVED_NAME, DerivedStore

        if not (shelf.palace_store / DERIVED_NAME).exists():
            DerivedStore(shelf.palace_store).close()
        with cleanup.ledger(shelf.root, write=True) as db:
            if sweep:
                db.execute("DELETE FROM row_cursor")
            old, _ = _service(db)
            stamp = _stamp(shelf)
            if sweep or old is None or _lost(shelf, db, old):
                tables = _catalog(shelf)
                _sync(shelf, db, tables)
                for table in tables:
                    pending = []
                    for row in db.execute(
                        "SELECT * FROM row_state WHERE tid=? AND since IS NULL", (table.table_id,)
                    ):
                        job = _Job(*row)
                        current = _current(shelf, job)
                        if not current:
                            raise cleanup._recovery()
                        plan = _plan(shelf, job, current, identity)
                        if not _confirmed(conn, identity, job, plan):
                            pending.append(
                                replace(
                                    job, since=int(time.time() * 1000), state="pending", dirty=1
                                )
                            )
                    for job in pending:
                        _save(db, job)
                    if pending:
                        cleanup.wake(shelf)
                db.execute("UPDATE row_service SET stamp=?", (stamp,))


def _batch(shelf: Shelf, limit: int, retry_uncertain: bool) -> list[_Job]:
    """Round-robin even across small bounded calls. Oldest unresolved key first."""
    with cleanup.ledger(shelf.root) as db:
        if _service(db)[1] > time.time():
            return []
        ids = [
            row[0]
            for row in db.execute(
                "SELECT DISTINCT tid FROM row_state WHERE since IS NOT NULL"
                " AND (? OR uncertain=0) ORDER BY tid",
                (retry_uncertain,),
            )
        ]
        if shelf._row_turn in ids:
            pos = ids.index(shelf._row_turn) + 1
            ids = ids[pos:] + ids[:pos]
        cursors = deque(
            db.execute(
                "SELECT * FROM row_state WHERE tid=? AND since IS NOT NULL AND (? OR uncertain=0) "
                "ORDER BY since,key LIMIT ?",
                (tid, retry_uncertain, limit),
            )
            for tid in ids[:limit]
        )
        result = []
        while cursors and len(result) < limit:
            queue = cursors.popleft()
            if row := queue.fetchone():
                result.append(_Job(*row))
                cursors.append(queue)
        return result


def _start(shelf: Shelf, job: _Job, identity, retire: list[_Job]):
    """Reuse a proven current projection, including after a lost acknowledgement."""
    current = _current(shelf, job)
    if current is None:
        return None
    if job.dirty:
        # Cleanup can finish this key during an earlier row's provider
        # call. Never restore a retired proof or its compaction debt.
        with cleanup.ledger(shelf.root) as db:
            job = _record(db, job.tid, job.key)
        if job.since is None:
            return None
    plan = _plan(shelf, job, current, identity)
    if job.proof or plan is None:
        with _snapshot(shelf) as conn:
            if _confirmed(conn, identity, job, plan):
                _acknowledge(shelf, job, indexed=plan is not None)
                return None
    if plan is None:
        retire.append(job)
        return None
    with cleanup.ledger(shelf.root, write=True) as db:
        _save(db, replace(job, state="calling", uncertain=1, failure="provider-outcome-unknown"))
    shelf._row_flight = (job.tid, job.key)
    return plan


def _retire(shelf: Shelf, jobs: list[_Job], control: CallControl) -> None:
    """Recheck blank projections after dispatch and compact their paths once."""
    from biblios import history

    with cleanup.locked(shelf, control, "index"), cleanup.writer(shelf.root):
        control.check("index")
        shelf._refuse_if_sealed()
        current = [job for job in jobs if _current(shelf, job)]
        if not current:
            return
        cleanup._local(shelf, exclusive=True)
        history._retire_index(shelf.local_binding(), [], rows=[job.path for job in current])
        (shelf.palace_store / "consumer-readable.json").unlink(missing_ok=True)
        with cleanup.ledger(shelf.root, write=True) as db:
            for job in current:
                _save(db, _settled(replace(job, dirty=0), False))


def _failed(shelf: Shelf, job: _Job, error: Exception) -> bool:
    outcome = provider_outcome([error])
    with shelf._mutex:
        if shelf._closed:
            return True
        with cleanup.ledger(shelf.root, write=True) as db:
            if outcome.throttled:
                until = time.time() + (
                    outcome.retry_after if outcome.retry_after is not None else 1.0
                )
                db.execute("UPDATE row_service SET backoff=max(backoff,?)", (until,))
            if _current(shelf, job):
                live = _record(db, job.tid, job.key)
                _save(
                    db,
                    replace(
                        live,
                        state="pending",
                        failure=outcome.code,
                        uncertain=int(not outcome.definite),
                    ),
                )
    return outcome.throttled


def _embed(
    shelf: Shelf, job: _Job, identity, plan, embedder: Embedder, control: CallControl
) -> tuple[int, list[list[float]] | None, bool]:
    """Return completed calls, publishable vectors and whether to stop the batch."""
    from biblios import core

    def stale() -> bool:
        with cleanup.locked(shelf, control, "embedding"):
            return not _current(shelf, job)

    calls = 0
    vectors = []
    try:
        with (
            call_scope(deadline=control.deadline, cancelled=control.cancelled),
            call_scope(cancelled=stale),
        ):
            for start in range(0, len(plan.embed_inputs), EMBED_SLICE):
                batch = list(plan.embed_inputs[start : start + EMBED_SLICE])
                control.check("embedding")
                if stale():
                    return calls, None, False
                try:
                    answer = embedder.embed(batch)
                except Exception as error:
                    raise core._raised(error)
                calls += 1
                vectors.extend(core.checked_vectors(identity, batch, answer))
    except Exception as error:
        throttled = _failed(shelf, job, error)
        if isinstance(error, ConsumerError) and error.code in (
            "cancelled",
            "deadline-exceeded",
            "cancellation-failed",
        ):
            raise
        return calls, None, throttled
    return calls, vectors, False


def _publish(shelf: Shelf, job: _Job, identity, plan, vectors, control: CallControl) -> None:
    """Take the writer only after dispatch, then check under the source mutex."""
    from biblios import core

    proof = _proof(identity, plan, vectors)
    # The provider returned. Save evidence *before* waiting for the writer.
    # A timeout leaves ordinary work, never an ambiguous dispatch. A crash
    # after the index commit can still settle by readback alone.
    with shelf._mutex:
        if not _current(shelf, job):
            return
        with cleanup.ledger(shelf.root, write=True) as db:
            live = _record(db, job.tid, job.key)
            staged = replace(live, state="prepared", proof=proof, uncertain=0, failure=None)
            _save(db, staged)
    control.check("index")
    timeout = 5.0
    if control.deadline is not None:
        timeout = min(timeout, max(0.0, control.deadline - time.monotonic()))
    try:
        with writer_lock(shelf.palace_store, operation="row publication", timeout=timeout):
            with cleanup.locked(shelf, control, "index"):
                control.check("index", effect="uncertain")
                if not _current(shelf, job):
                    return
                shelf._refuse_if_sealed()
                if identity != _identity(shelf):
                    raise ConsumerError(
                        "index-identity-mismatch", stage="index", effect="uncertain"
                    )
                # Reclamation may have retired the previous path while we
                # waited. Preserve its compaction result and renew the proof.
                with cleanup.ledger(shelf.root, write=True) as db:
                    live = _record(db, job.tid, job.key)
                    if live != staged:
                        staged = replace(staged, dirty=live.dirty)
                        _save(db, staged)
            # The index writer excludes disposal and another publication.
            # A row edit may commit while Palace writes the previous version.
            with core._open_index(shelf, shelf.palace_store, identity) as conn:
                core.mark_accepted_ever(shelf.palace_store)
                (shelf.palace_store / "consumer-readable.json").unlink(missing_ok=True)
                commit_plan(
                    conn=conn, plan=plan, embeddings=vectors, identity=identity, log=lambda _: None
                )
                if not _confirmed(conn, identity, staged, plan):
                    raise ConsumerError(
                        "row-publication-incomplete", stage="index", effect="recovery-required"
                    )
            with cleanup.locked(shelf, control, "index"):
                if _current(shelf, job):
                    _acknowledge(shelf, staged, indexed=True)
    except WriterLockTimeout as error:
        raise ConsumerError("writer-busy", stage="index") from error


def reconcile(
    shelf: Shelf,
    embedder: Embedder,
    *,
    limit: int,
    retry_uncertain: bool,
    sweep: bool,
    control: CallControl,
    literal_representation: EmbeddingRepresentation | None = None,
    drain: bool = False,
    should_yield: Callable[[], bool] | None = None,
) -> RowBatch:
    if (
        type(limit) is not int
        or not 1 <= limit <= 1024
        or type(retry_uncertain) is not bool
        or type(sweep) is not bool
    ):
        raise ConsumerError("request-invalid", stage="index")
    if not shelf._table_store:
        return RowBatch(0, 0, ())
    if not shelf._row_lock.acquire(blocking=False):
        raise ConsumerError("row-worker-busy", stage="index")
    shelf._row_failure = None
    processed = calls = 0
    remaining = limit
    try:
        if not sweep:
            _discover(shelf, control)
        with ExitStack() as index:
            with cleanup.locked(shelf, control, "index"):
                control.check("index")
                shelf._refuse_if_sealed()
                identity = _identity(shelf)
                # Only dispatch needs the caller's explicit declaration. Reads and
                # cleanup reproduce the inputs using the verified store identity.
                expected = parse_representation(identity.convention)
                if (
                    type(literal_representation) is not type(expected)
                    or literal_representation != expected
                ):
                    raise ConsumerError("representation-mismatch", stage="index")
                index.enter_context(cleanup.writer(shelf.root))
            _prepare(shelf, identity, control, sweep=sweep)
        with cleanup.locked(shelf, control, "index"):
            control.check("index")
            shelf._refuse_if_sealed()
            if drain:
                # A writer can keep adding work faster than the provider can
                # consume it. Bound this pass by the backlog at admission.
                with cleanup.ledger(shelf.root) as db:
                    remaining = db.execute(
                        "SELECT count(*) FROM row_state WHERE since IS NOT NULL AND uncertain=0"
                    ).fetchone()[0]
            jobs = _batch(shelf, limit, retry_uncertain)
        while jobs:
            retire = []
            for job in jobs:
                if should_yield is not None and should_yield():
                    remaining = 0
                    break
                with cleanup.locked(shelf, control, "index"):
                    control.check("index")
                    shelf._ensure_open()
                    shelf._row_turn = job.tid
                    plan = _start(shelf, job, identity, retire)
                if plan is not None:
                    try:
                        count, vectors, throttled = _embed(
                            shelf, job, identity, plan, embedder, control
                        )
                        calls += count
                        if throttled:
                            remaining = 0
                            break
                        if vectors is None:
                            # A superseded row needs no retry in this pass.
                            # A live failure must not be admitted a second time.
                            with shelf._mutex:
                                if _current(shelf, job):
                                    remaining = 0
                            continue
                        _publish(shelf, job, identity, plan, vectors, control)
                    finally:
                        shelf._row_flight = None
                processed += 1
            if retire:
                _retire(shelf, retire, control)
            remaining -= len(jobs)
            if remaining <= 0 or len(jobs) < limit:
                break
            _discover(shelf, control)
            with cleanup.locked(shelf, control, "index"):
                jobs = _batch(shelf, min(limit, remaining), False)
    except ConsumerError as error:
        shelf._row_failure = error.code
        raise
    finally:
        shelf._row_lock.release()
    return RowBatch(processed, calls, progress(shelf))


def problems(shelf: Shelf) -> tuple[str, ...]:
    """Full independent source, coverage and physical membership check."""
    if not shelf._table_store:
        return ()
    try:
        with shelf._mutex, cleanup.ledger(shelf.root) as db:
            tables = _catalog(shelf)
            if not store_built(shelf):
                return ("row index missing",) if tables else ()
            identity = _identity(shelf)
            with _snapshot(shelf) as conn:
                actual = dict(
                    conn.execute("SELECT path,watch_root FROM files WHERE path GLOB 'rows/*'")
                )
                expected = set()
                count = 0
                for table in tables:
                    after = 0
                    while after < table.sequence:
                        page = source.changes(shelf._handle, table.table_id, after=after, limit=64)
                        for change in page.changes:
                            if change.row is None:
                                continue
                            count += 1
                            job = _record(db, table.table_id, change.key)
                            if (
                                not job
                                or job.since is not None
                                or job.rid != change.row.row_id
                                or job.schema != table.schema_revision
                                or job.version != change.row.version
                            ):
                                return ("row coverage incomplete",)
                            root = actual.get(job.path) if shelf.sealed else None
                            plan = _plan(shelf, job, (table, change.row), identity, root)
                            if plan:
                                expected.add(job.path)
                            if job.state != ("indexed" if plan else "retired") or not _confirmed(
                                conn, identity, job, plan
                            ):
                                return ("row index differs from current projection",)
                        after = page.through
                if (
                    count != db.execute("SELECT count(*) FROM row_state").fetchone()[0]
                    or expected != set(actual)
                    or len(set(actual.values())) > 1
                    or conn.execute(
                        "SELECT 1 FROM chunks c WHERE c.path GLOB 'rows/*' AND NOT EXISTS "
                        "(SELECT 1 FROM files f WHERE f.path=c.path"
                        " AND f.watch_root=c.watch_root) LIMIT 1"
                    ).fetchone()
                ):
                    return ("unexpected row index membership",)
    except Exception:
        return ("row index unreadable",)
    return ()


def _waiting(shelf: Shelf, failure: str | None, uncertain: int) -> RowWait:
    if uncertain:
        return RowWait("failed", failure or "provider-outcome-unknown")
    if shelf._row_failure and shelf._row_failure not in (
        "writer-busy",
        "cancelled",
        "deadline-exceeded",
    ):
        return RowWait("failed", shelf._row_failure)
    return RowWait("pending", failure or shelf._row_failure)


def _outcome(shelf: Shelf, receipt: RowReceipt) -> RowWait:
    from biblios.tables import RowReceipt

    if (
        type(receipt) is not RowReceipt
        or receipt.shelf_id != shelf.shelf_id
        or receipt.namespace_id != shelf._namespace_id
    ):
        raise ConsumerError("receipt-invalid", stage="read")
    saved = source.row_operation(shelf._handle, receipt.operation_id)
    if not saved:
        raise ConsumerError("receipt-invalid", stage="read")
    if saved.redacted:
        if cleanup._erasure(shelf):
            return RowWait("failed", "cleanup-pending")
        return RowWait("retired")
    if any(getattr(receipt, k) != v for k, v in vars(saved).items()):
        raise ConsumerError("receipt-invalid", stage="read")
    table = source.get_table(shelf._handle, saved.table_id)
    if table.schema_revision != saved.schema_revision:
        return RowWait("superseded")
    if saved.kind == "select-columns":
        with cleanup.ledger(shelf.root) as db:
            state = _table_progress(shelf, db, table, saved.sequence)
        if state.pending:
            return _waiting(shelf, state.last_failure, state.uncertain)
        return RowWait("indexed" if table.searchable else "retired")
    current = source.get_row(shelf._handle, table.table_id, saved.row_id)
    if current.version != saved.version:
        return RowWait("superseded")
    with cleanup.ledger(shelf.root) as db:
        job = _record(db, table.table_id, source.row_key(current.row_id))
    if not job or job.version != saved.version or job.schema != saved.schema_revision:
        return _waiting(shelf, None, 0)
    if job.since is not None:
        if (job.tid, job.key) == shelf._row_flight:
            return RowWait("pending")
        return _waiting(shelf, job.failure, job.uncertain)
    if not store_built(shelf):
        return RowWait("failed", "index-missing")
    identity = _identity(shelf)
    with _snapshot(shelf) as conn:
        found = conn.execute("SELECT watch_root FROM files WHERE path=?", (job.path,)).fetchone()
        plan = _plan(
            shelf, job, (table, current), identity, found[0] if shelf.sealed and found else None
        )
        if not _confirmed(conn, identity, job, plan):
            return RowWait("failed", "index-incomplete")
    return RowWait("indexed" if plan is not None else "retired")


def wait(owner: TableAccess, receipt: RowReceipt, timeout: float, control: CallControl) -> RowWait:
    if type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout < 0:
        raise ConsumerError("request-invalid", stage="read")
    end = time.monotonic() + timeout
    while True:
        with owner._table_access(control) as shelf:
            result = _outcome(shelf, receipt)
        remaining = end - time.monotonic()
        if result.outcome != "pending" or remaining <= 0:
            return result
        time.sleep(min(remaining, 0.05))


def _due(shelf: Shelf) -> bool:
    """Keep idle polling cheap, even after a large import or a missed wake."""
    if not shelf._table_store:
        return False
    with cleanup.ledger(shelf.root) as db:
        stamp, backoff = _service(db)
        if backoff > time.time():
            return False
        return (
            _lost(shelf, db, stamp)
            or db.execute(
                "SELECT 1 FROM row_state WHERE since IS NOT NULL AND uncertain=0 LIMIT 1"
            ).fetchone()
            is not None
            or any(_through(db, t) < t.sequence for t in _catalog(shelf))
        )


class RowWorker:
    """Opt-in coalescing service. Exiting signals cancellation and drains the active call."""

    def __init__(
        self,
        owner: TableAccess,
        embedder: Embedder,
        *,
        limit: int,
        coalesce: float,
        literal_representation: EmbeddingRepresentation | None = None,
    ):
        if (
            type(limit) is not int
            or not 1 <= limit <= 1024
            or type(coalesce) not in (int, float)
            or not 0 < coalesce <= 30
        ):
            raise ConsumerError("request-invalid", stage="index")
        self.owner = owner
        self.embedder = embedder
        self.literal_representation = literal_representation
        self.limit = limit
        self.coalesce = coalesce
        self.failure: str | None = None
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="biblios-rows", daemon=True)

    @property
    def running(self) -> bool:
        return self._thread.is_alive() and not self._stop.is_set()

    def wake(self) -> None:
        self._wake.set()

    def __enter__(self) -> RowWorker:
        with self.owner._table_access(CallControl(), write=True) as shelf:
            if shelf._row_worker is not None or self._thread.ident is not None:
                raise ConsumerError("row-worker-busy", stage="index")
            self._shelf = shelf
            shelf._row_worker = self
            self.wake()
            try:
                self._thread.start()
            except BaseException:
                shelf._row_worker = None
                raise
        return self

    def stop(self) -> None:
        """Signal a stop without blocking a provider or holding the shelf mutex."""
        self._stop.set()
        self.wake()

    def __exit__(self, *exc: object) -> None:
        self.stop()
        self._thread.join()

    def _run(self) -> None:
        control = CallControl(cancelled=self._stop.is_set)
        try:
            while not self._stop.is_set():
                # The delay starts at the first wake. Further edits do not restart it.
                self._wake.wait(2.0)
                self._wake.clear()
                if self._stop.wait(self.coalesce):
                    break
                try:
                    with self.owner._table_access(control) as shelf:
                        if not _due(shelf):
                            continue
                    batch = self.owner.reconcile_rows(
                        embedder=self.embedder,
                        literal_representation=self.literal_representation,
                        limit=self.limit,
                        control=control,
                    )
                    self.failure = None
                    if batch.processed == self.limit:
                        self.wake()
                except ConsumerError as error:
                    if error.code not in ("writer-busy", "row-worker-busy"):
                        self.failure = error.code
                except Exception:
                    self.failure = "row-index-failed"
        finally:
            with self._shelf._mutex:
                self._shelf._row_worker = None


@dataclass(frozen=True, slots=True)
class RowHit:
    """One current row part. The path is the table path. Parts count from one."""

    shelf_id: str
    table_id: str
    row_id: str
    version: int
    schema_revision: int
    path: str
    part: int
    parts: int
    chunk: str
    rrf_score: float
    bm25_score: float | None
    vec_distance: float | None
    rerank_score: float | None
    rerank_status: RerankStatus

    @property
    def snippet(self) -> str:
        return self.chunk


def _approved(shelf: Shelf, evidence) -> tuple[_Job, int, int] | None:
    from biblios.core import _text_digest

    names = evidence.path.split("/")
    if len(names) != 3 or not shelf._table_store or evidence.status != "verified":
        return None
    _, tid, key = names
    with cleanup.ledger(shelf.root) as db:
        job = _record(db, tid, key)
    if not job or job.state != "indexed" or not job.proof:
        return None
    current = _current(shelf, job)
    if not current or not evidence.watch_root:
        return None
    plan = _plan(
        shelf, job, current, evidence.identity, evidence.watch_root if shelf.sealed else None
    )
    if (
        not plan
        or evidence.watch_root != plan.watch_root
        or evidence.file_hash != plan.file_row.file_hash
        or not isinstance(evidence.vector_f32, bytes)
    ):
        return None
    parts = json.loads(job.proof)
    if len(parts) != len(plan.rows):
        return None
    for i, r in enumerate(plan.rows):
        if r.chunk_id != evidence.chunk_id:
            continue
        if (
            r.body != evidence.body
            or r.section_index != evidence.section_index
            or r.window_index != evidence.window_index
            or r.body_hash != evidence.body_hash
            or evidence.input_sha256 != _text_digest(plan.embed_inputs[i])
            or _part(evidence.identity, r.chunk_id, evidence.input_sha256, evidence.vector_f32)
            != parts[i]
        ):
            return None
        return job, i + 1, len(parts)
    return None


class RowCheck:
    """Reauthorize each candidate against its version and its actual retrieved part."""

    def __init__(self, shelf: Shelf, include: bool):
        self.shelf = shelf
        self.include = include
        self.approved: dict[str, _Job] = {}
        self.incomplete = False

    def admit(self, evidence) -> bool:
        with self.shelf._mutex:
            if self.include and (result := _approved(self.shelf, evidence)):
                self.approved[evidence.path] = result[0]
                return True
            return False

    def stale(self) -> bool:
        with self.shelf._mutex:
            return any(not _current(self.shelf, job) for job in self.approved.values())

    def hit(self, raw, status, evidence) -> RowHit | None:
        if (
            not self.include
            or not evidence.watch_root
            or Path(raw.path) != Path(evidence.watch_root) / evidence.path
            or evidence.chunk_id != raw.chunk_id
        ):
            return None
        with self.shelf._mutex:
            result = _approved(self.shelf, evidence)
            if not result:
                return None
            job, part, parts = result
            before = self.approved.get(evidence.path)
            if not before or (job.version, job.schema, job.proof) != (
                before.version,
                before.schema,
                before.proof,
            ):
                return None
            return RowHit(
                self.shelf.shelf_id,
                job.tid,
                job.rid,
                job.version,
                job.schema,
                self.shelf.path_of(job.tid),
                part,
                parts,
                evidence.body,
                raw.rrf_score,
                raw.bm25_score,
                raw.vec_distance,
                raw.rerank_score,
                status,
            )
