"""Permanent removal and deferred reclamation for a locally owned shelf.

The shelf ledger records authority before changing Castle. A cutover has one
predecessor and one successor. Only the final ledger commit makes the new
binding usable, retires the intent and leaves digest-only replay receipts.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
import tempfile
import threading
import time
import unicodedata
import uuid
from collections.abc import Collection, Iterator
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, BinaryIO

from castle import tables as source
from castle.namespace import (
    AuthorizedSession,
    MutationRequest,
    MutationResult,
    NamespaceError,
    NamespaceHandle,
    canonical_bytes,
    namespace_operation,
    open_namespace,
    recover_namespace,
)
from castle.namespace_environment import LocalSession
from castle.namespace_excision import execute_cleanup, propose_cleanup
from castle.store_state import StoreIdentity, read_store_identity
from palace.writer_lock import WriterLockTimeout, writer_lock

from biblios.control import (
    CallControl,
    ConsumerError,
    Stage,
    durable_writes,
    save_checkpoint,
    sync_directory,
    write_database,
)
from biblios.errors import BibliosError

if TYPE_CHECKING:
    from biblios.binding import ShelfBinding
    from biblios.shelf import Shelf, ShelfManifest

MANAGED_SCHEMA = "biblios.shelf/2"
EXCISION_NAME = "consumer-excision.json"
EXCISION_PARTIAL = Path(EXCISION_NAME).with_suffix(".partial")
DELETE_KINDS = ("delete-entry", "delete-subtree", "delete-snapshot")
_LEDGER = "cleanup.sqlite"
_BATCH = 64
_DELAY = 5.0
_BUSY = {"writer-busy", "reader-active"}


@dataclass(frozen=True, slots=True)
class CleanupStatus:
    """Outstanding edits, independent content references and the last safe diagnostic."""

    pending: int = 0
    retained: int = 0
    last_failure: str | None = None
    recovery_required: bool = False


def _recovery() -> ConsumerError:
    return ConsumerError("cleanup-recovery-required", stage="history", effect="recovery-required")


def _location(root: Path, leaf: str) -> Path:
    # An explicit caller may have supplied the predecessor's name. Only a
    # direct, non-redirected child can be managed by the directory owner.
    if not isinstance(leaf, str) or not leaf or leaf in {".", ".."} or Path(leaf).name != leaf:
        raise _recovery()
    path = root / leaf
    if path.is_symlink() or (path.exists() and not path.is_dir()):
        raise _recovery()
    return path


@contextmanager
def ledger(
    root: Path, *, write: bool = False, create: bool = False
) -> Iterator[sqlite3.Connection]:
    file = root / _LEDGER
    for suffix in ("", "-journal", "-wal", "-shm"):
        path = file.with_name(file.name + suffix)
        if path.is_symlink() or (path.exists() and path.stat().st_nlink != 1):
            raise _recovery()
    if not create and not file.exists():
        raise BibliosError(f"unsupported shelf schema: {MANAGED_SCHEMA} requires {_LEDGER}")
    mode = "rwc" if create else "rw" if write else "ro"
    try:
        with closing(sqlite3.connect(file.as_uri() + "?mode=" + mode, uri=True, timeout=1)) as db:
            if write or create:
                db.execute("PRAGMA secure_delete=ON")
                durable_writes(db)
            with db:
                yield db
    except sqlite3.Error as error:
        raise _recovery() from error


def has_tables(db: sqlite3.Connection) -> bool:
    return bool(
        db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='row_state'").fetchone()
    )


def _initialized(db: sqlite3.Connection, manifest: ShelfManifest) -> bool:
    # A first writer can die before the initial schema transaction commits.
    # No request can have been dispatched from an uninitialized /1 ledger.
    return manifest.schema == MANAGED_SCHEMA or bool(
        db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='owner'").fetchone()
    )


def _state(db: sqlite3.Connection, shelf_id: str) -> tuple[str, str, dict | None]:
    row = db.execute("SELECT shelf,namespace,castle,intent FROM owner WHERE id=1").fetchone()
    if not row or row[0] != shelf_id:
        raise _recovery()
    if row[3] is None:
        return row[1], row[2], None
    try:
        doc = json.loads(row[3])
        if not isinstance(doc, dict) or not doc:
            raise _recovery()
        if "publication" in doc:
            edit = db.execute(
                "SELECT * FROM edits WHERE operation=?", (doc["operation_id"],)
            ).fetchone()
            if doc.get("local_digest") != _publication_digest(doc, edit):
                raise _recovery()
    except (KeyError, TypeError, ValueError, NamespaceError) as error:
        raise _recovery() from error
    return row[1], row[2], doc


def active_root(root: Path, manifest: ShelfManifest) -> Path:
    from biblios.shelf import CASTLE_DIR

    if manifest.schema != MANAGED_SCHEMA:
        return root / CASTLE_DIR
    with ledger(root) as db:
        _, leaf, intent = _state(db, manifest.shelf_id)
    if intent:
        raise _recovery()
    if (
        isinstance(leaf, str)
        and len(Path(leaf).parts) > 1
        and not (Path(leaf).is_absolute() or ".." in Path(leaf).parts)
    ):
        raise ConsumerError("local-ownership-required", stage="history")
    return _location(root, leaf)


def _check_path(path: Path) -> None:
    """Only local regular files with one name can enter a destructive batch."""
    if path.is_symlink() or (
        path.exists() and not path.is_dir() and (not path.is_file() or path.stat().st_nlink != 1)
    ):
        raise ConsumerError("artifact-outside-domain", stage="history")


def _check_tree(path: Path) -> None:
    _check_path(path)
    if path.is_dir():
        for child in path.iterdir():
            _check_tree(child)


def _work_root(scratch: Path) -> Path:
    work = scratch / "consumer"
    for path in (scratch, work):
        if path.is_symlink() or (path.exists() and not path.is_dir()):
            raise ConsumerError("artifact-outside-domain", stage="binding")
    return work


def temporary_work(scratch: Path) -> tempfile.TemporaryDirectory[str]:
    """Keep all Biblios input copies under the disposable part of this binding."""
    work = _work_root(scratch)
    work.mkdir(mode=0o700, parents=True, exist_ok=True)
    return tempfile.TemporaryDirectory(dir=work)


_MIRROR_OUTPUT = ".biblios-render-"


@contextmanager
def mirror_output(scratch: Path, mirror: Path) -> Iterator[tuple[Path, BinaryIO]]:
    """Never stream partial output into the name that can hold a displaced edit."""
    work = _work_root(scratch)
    work.mkdir(mode=0o700, parents=True, exist_ok=True)
    name = _MIRROR_OUTPUT + uuid.uuid4().hex
    across = work.stat().st_dev != mirror.stat().st_dev
    output = (mirror if across else work) / name
    descriptor = os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    with os.fdopen(descriptor, "wb") as stream:
        if across:
            # A rename must stay on the mirror device. Remember this private name
            # and file identity in the same disposable workspace before writing.
            ticket = work / (name + "." + str(os.fstat(stream.fileno()).st_ino))
            ticket.mkdir()
            sync_directory(work)
            sync_directory(scratch)
            sync_directory(scratch.parent)
        yield output, stream
    if across:
        sync_directory(mirror)
        ticket.rmdir()


def discard_work(scratch: Path, mirror: Path) -> None:
    """Under both writers. Scratch is never an input to conversion recovery."""
    work = _work_root(scratch)
    if work.exists():
        for ticket in work.glob(_MIRROR_OUTPUT + "*.*"):
            # Only our empty reservation names a file outside scratch. Never
            # follow a link or remove a different file now occupying that name.
            if not re.fullmatch(r"[a-f0-9]{32}\.[0-9]+", ticket.name.removeprefix(_MIRROR_OUTPUT)):
                continue
            if ticket.is_symlink() or not ticket.is_dir() or any(ticket.iterdir()):
                raise _recovery()
            name, number = ticket.name.rsplit(".", 1)
            output = mirror / name
            _check_path(output)
            if output.exists():
                if not output.is_file() or output.stat().st_ino != int(number):
                    raise _recovery()
                output.unlink()
            sync_directory(mirror)
        shutil.rmtree(work)
        if work.exists(follow_symlinks=False):
            raise _recovery()


def _check_artifacts(binding: ShelfBinding) -> None:
    """The owner can keep independent material alongside the five declared roots."""
    _fixed_paths(binding.root, binding.palace_root)
    _work_root(binding.scratch_root)
    for store in (
        binding.namespace_root,
        binding.castle_root,
        binding.mirror_root,
        binding.palace_root,
        binding.scratch_root,
    ):
        _check_tree(store)


def _stores(root: Path) -> tuple[Path, ...]:
    from biblios.derived import DERIVED_NAME, VOLATILE_NAME

    return root / "index" / "chunks.sqlite", root / DERIVED_NAME, root / VOLATILE_NAME


def _fixed_paths(root: Path, palace: Path) -> None:
    from biblios.shelf import MANIFEST_NAME, NAMESPACE_LOCK

    for path in (
        root / MANIFEST_NAME,
        root / NAMESPACE_LOCK,
        palace,
        palace / "meta",
        palace / "meta/index-writer.lock",
        palace / "index",
    ):
        _check_path(path)
    for database in (*_stores(palace), root / _LEDGER):
        for suffix in ("", "-wal", "-shm", "-journal"):
            _check_path(database.with_name(database.name + suffix))


def _ready(palace: Path, mirror: Path) -> None:
    """Preflight the real stores before the irreversible namespace transition.

    Castle's exclusive domain lock and the Palace writer exclude cooperating
    processes throughout. Refuse even stray SQLite snapshots detected here.
    """
    import sqlite_vec
    from palace.index.schema import QUALIFIED_SQLITE_VEC_VERSION

    if (palace / EXCISION_PARTIAL).is_dir():
        raise ConsumerError("artifact-outside-domain", stage="history")
    for database in _stores(palace):
        if not database.is_file():
            continue
        try:
            with closing(write_database(database, timeout=0)) as conn:
                conn.execute("PRAGMA locking_mode=EXCLUSIVE")
                conn.execute("BEGIN EXCLUSIVE")
                conn.rollback()
                if conn.execute("PRAGMA journal_mode").fetchone()[0] not in (
                    "wal",
                    "delete",
                    "truncate",
                ):
                    raise ConsumerError("journal-mode-unsupported", stage="history")
                if database.name != "chunks.sqlite":
                    continue
                if conn.execute(
                    "SELECT 1 FROM files WHERE watch_root<>? LIMIT 1", (str(mirror.resolve()),)
                ).fetchone():
                    raise ConsumerError("index-root-moved", stage="history")
                conn.enable_load_extension(True)
                sqlite_vec.load(conn)
                conn.enable_load_extension(False)
                if (
                    conn.execute("SELECT vec_version()").fetchone()[0]
                    != QUALIFIED_SQLITE_VEC_VERSION
                    or dict(conn.execute("SELECT key,value FROM chunks_vec_info")).get(
                        "CREATE_VERSION"
                    )
                    != QUALIFIED_SQLITE_VEC_VERSION
                ):
                    raise ConsumerError("index-layout-unsupported", stage="history")
        except sqlite3.Error as error:
            if getattr(error, "sqlite_errorcode", None) in (
                sqlite3.SQLITE_BUSY,
                sqlite3.SQLITE_LOCKED,
            ):
                raise ConsumerError("reader-active", stage="history") from error
            raise ConsumerError("store-unavailable", stage="history") from error


def _custody(shelf: Shelf) -> str | None:
    from biblios.shelf import MIRROR_DIR, NAMESPACE_DIR, NAMESPACE_LOCK, PALACE_DIR

    if not shelf._owns_handle:
        return "owned-binding-required"
    if shelf._handle.read_only:
        return "read-only"
    binding = shelf.local_binding()
    root = shelf.root
    session = shelf._handle.session
    paths = (
        (binding.namespace_root, NAMESPACE_DIR),
        (binding.palace_root, PALACE_DIR),
        (binding.mirror_root, MIRROR_DIR),
        (binding.scratch_root, "scratch"),
    )
    if (
        type(session) is not LocalSession
        or session.domain_lock != root / NAMESPACE_LOCK
        or any(path.parent.resolve() != root or path.name != name for path, name in paths)
        or binding.castle_root.parent.resolve() != root
    ):
        return "local-ownership-required"
    return None


def _local(shelf: Shelf, *, exclusive: bool) -> None:
    """Edits on borrowed or external bindings queue work without taking custody."""
    from biblios.binding import validate_handle

    shelf._refuse_if_sealed()
    if exclusive and (reason := _custody(shelf)):
        raise ConsumerError(reason, stage="history")
    binding = shelf.local_binding()
    _fixed_paths(shelf.root, binding.palace_root)
    if exclusive:
        if shelf._searches:
            raise ConsumerError("reader-active", stage="history")
        # A legacy explicit cutover has an admitted binding but no ledger yet.
        if shelf.manifest.schema == MANAGED_SCHEMA and shelf.castle_root != active_root(
            shelf.root, shelf.manifest
        ):
            raise _recovery()
        _check_artifacts(binding)
        _ready(binding.palace_root, binding.mirror_root)
    validate_handle(binding, shelf._handle)


def enable(shelf: Shelf, *, pending: dict) -> None:
    """Prepare the ledger, deferring the shelf's format change until Castle commits."""
    if shelf.manifest.schema == MANAGED_SCHEMA:
        return
    # Only an exclusively created file belongs to this attempt on abort.
    try:
        (shelf.root / _LEDGER).touch(mode=0o600, exist_ok=False)
    except FileExistsError:
        pass
    else:
        pending["created_ledger"] = True
    with ledger(shelf.root, create=True) as db:
        db.executescript("""
            BEGIN IMMEDIATE;
            CREATE TABLE IF NOT EXISTS owner(
                id INTEGER PRIMARY KEY CHECK(id=1), shelf TEXT, namespace TEXT,
                castle TEXT, intent TEXT, failure TEXT
            );
            CREATE TABLE IF NOT EXISTS edits(
                operation TEXT PRIMARY KEY, entry TEXT, content TEXT, digest TEXT, revision INTEGER
            );
            CREATE TABLE IF NOT EXISTS retained(
                entry TEXT, content TEXT, revision INTEGER, PRIMARY KEY(entry,content)
            );
            CREATE TABLE IF NOT EXISTS retired(
                operation TEXT PRIMARY KEY, kind TEXT, fingerprint TEXT, binding TEXT,
                rev_before INTEGER, rev_after INTEGER
            );
        """)
        db.execute(
            "INSERT OR IGNORE INTO owner VALUES(1,?,?,?,NULL,NULL)",
            (
                shelf.shelf_id,
                shelf._namespace_id,
                str(shelf.castle_root.resolve().relative_to(shelf.root)),
            ),
        )
        if _state(db, shelf.shelf_id) != (
            shelf._namespace_id,
            str(shelf.castle_root.resolve().relative_to(shelf.root)),
            None,
        ):
            raise _recovery()


def _publish(root: Path, manifest: ShelfManifest) -> ShelfManifest:
    from biblios.shelf import MANIFEST_NAME

    if manifest.schema == MANAGED_SCHEMA:
        return manifest
    current = replace(manifest, schema=MANAGED_SCHEMA)
    save_checkpoint(root / MANIFEST_NAME, asdict(current), stage="history")
    return current


def abort_reservation(root: Path, document: dict, marker: Path | None = None) -> None:
    """Under the admitted writer, undo only this attempt's provisional bookkeeping."""
    from biblios.shelf import MANIFEST_NAME, ShelfManifest

    if document.get("created_ledger"):
        manifest = ShelfManifest.read(root / MANIFEST_NAME)
        with ledger(root) as db:
            if manifest.schema == MANAGED_SCHEMA or _state(db, manifest.shelf_id) != (
                document["namespace"],
                document["predecessor"],
                None if marker else document,
            ):
                raise _recovery()
    if marker is not None:
        restore_marker(marker, document["previous"])
    if document.get("created_ledger"):
        (root / _LEDGER).unlink()
        sync_directory(root)
    elif marker is None:
        with ledger(root, write=True) as db:
            if _state(db, document["shelf"])[2] != document:
                raise _recovery()
            if document.get("publication") == "replace-content":
                db.execute("DELETE FROM edits WHERE operation=?", (document["operation_id"],))
            db.execute("UPDATE owner SET intent=NULL")


def status(shelf: Shelf) -> CleanupStatus:
    with shelf._mutex:
        if shelf.manifest.schema != MANAGED_SCHEMA:
            return CleanupStatus()
        with ledger(shelf.root) as db:
            namespace, _, intent = _state(db, shelf.shelf_id)
            if namespace != shelf._namespace_id:
                raise _recovery()
            failure = db.execute("SELECT failure FROM owner").fetchone()[0]
            pending = db.execute("SELECT count(*) FROM edits").fetchone()[0]
            retained = db.execute("SELECT count(DISTINCT content) FROM retained").fetchone()[0]
            if shelf._table_store:
                from biblios import row_index

                pending += db.execute("SELECT count(*) FROM row_erase").fetchone()[0]
                pending += row_index.cleanup_count(shelf, db)
        if pending:
            failure = failure or _custody(shelf)
        return CleanupStatus(pending, retained, failure, intent is not None)


def _intent(shelf: Shelf, token: str) -> dict:
    """Pin the predecessor for a single operation under this owner."""
    return {
        "operation_id": token,
        "namespace": shelf._namespace_id,
        "shelf": shelf.shelf_id,
        "predecessor": str(shelf.castle_root.resolve().relative_to(shelf.root)),
        "expected": asdict(shelf._cas),
        "revision": shelf.revision,
    }


def _publication_digest(doc: dict, edit: tuple | None) -> str:
    # Castle binds the new content. The old version is only in the pending edit.
    return recipe_digest({**doc, "edit": list(edit) if edit else None})


@contextmanager
def _reservation(shelf: Shelf) -> Iterator[sqlite3.Connection]:
    """A lost ledger reply must fence this handle before the next mutation."""
    try:
        with ledger(shelf.root, write=True) as db:
            yield db
    except BaseException as error:
        shelf.close()
        if not isinstance(error, Exception):
            raise
        raise _recovery() from error


def _record_intent(shelf: Shelf, doc: dict, edit: tuple | None = None) -> None:
    enable(shelf, pending=doc)
    with _reservation(shelf) as db:
        if _state(db, shelf.shelf_id) != (doc["namespace"], doc["predecessor"], None):
            raise _recovery()
        if edit is not None:
            db.execute("INSERT OR IGNORE INTO edits VALUES(?,?,?,?,?)", edit)
            if db.execute("SELECT * FROM edits WHERE operation=?", (edit[0],)).fetchone() != edit:
                raise _recovery()
        if "publication" in doc:
            doc["local_digest"] = _publication_digest(doc, edit)
        db.execute("UPDATE owner SET intent=?", (json.dumps(doc),))


@contextmanager
def queued(shelf: Shelf, request: MutationRequest) -> Iterator[None]:
    """Reserve bookkeeping before dispatch. Only a committed operation publishes it."""
    entry = None
    if request.kind == "replace-content":
        entry = shelf._entry(request.args["entry_id"])
        if (
            entry is None
            or entry.cas_id is None
            or entry.cas_id == request.args["content"]["cas_id"]
        ):
            yield
            return
        _local(shelf, exclusive=False)
    elif request.kind != "create-table" or shelf._table_store:
        yield
        return

    doc = _intent(shelf, request.operation_id)
    if request.expected_revision != doc["revision"]:
        raise ConsumerError("namespace-revision-conflict", stage="curation")
    # The committed table fingerprint orders the selection by column, even
    # when the caller supplied a different order. Castle validates the input.
    if request.kind == "create-table":
        args = request.args
        fields = [c["name"] for c in args["columns"] if c["name"] in args["searchable"]]
        request = replace(request, args={**args, "searchable": fields})
    doc.update(
        publication=request.kind, digest=_fingerprint(request), local=_custody(shelf) is None
    )
    edit = None
    if entry is not None:
        edit = (
            request.operation_id,
            entry.entry_id,
            entry.cas_id,
            doc["digest"],
            request.expected_revision,
        )
    _record_intent(shelf, doc, edit)
    try:
        yield
    finally:
        try:
            committed = _finish_publication(shelf, doc)
        except BaseException as error:
            shelf.close()
            if not isinstance(error, Exception):
                raise
            raise _recovery() from error
        if committed and entry is not None:
            wake(shelf)


def _finish_publication(shelf: Shelf, doc: dict) -> bool:
    """Resolve a reservation using the admitted handle, including after a lost reply."""
    from biblios import row_index

    if shelf.sealed or shelf._handle.read_only:
        raise _recovery()
    operation, kind = doc["operation_id"], doc["publication"]
    if (
        kind not in ("create-table", "replace-content")
        or shelf.shelf_id != doc["shelf"]
        or shelf._namespace_id != doc["namespace"]
        or asdict(shelf._cas) != doc["expected"]
        or str(shelf.castle_root.resolve().relative_to(shelf.root)) != doc["predecessor"]
    ):
        raise _recovery()
    with ledger(shelf.root) as db:
        if _state(db, shelf.shelf_id) != (doc["namespace"], doc["predecessor"], doc):
            raise _recovery()
        shelf._table_store = has_tables(db)
    outcome = namespace_operation(shelf._handle, operation)
    if outcome.state in ("unknown", "rejected"):
        # This exact predecessor is admitted for writing, without a preparation,
        # and its revision has not moved. Unknown on its own proves nothing.
        if shelf.revision != doc["revision"]:
            raise _recovery()
        abort_reservation(shelf.root, doc)
        return False
    result = outcome.result
    if (
        outcome.state != "committed"
        or result is None
        or result.kind != kind
        or result.revision_before != doc["revision"]
        or result.revision_after != shelf.revision
        or result.request_fingerprint != doc["digest"]
        or result.cas_binding != shelf._cas
    ):
        raise _recovery()
    if kind == "create-table":
        row_index.install(shelf)
    shelf.manifest = _publish(shelf.root, shelf.manifest)
    with ledger(shelf.root, write=True) as db:
        if _state(db, shelf.shelf_id)[2] != doc:
            raise _recovery()
        db.execute("UPDATE owner SET intent=NULL")
    return True


def _grants(shelf: Shelf, found, selected: set[str], *, limit: int, drop: str | None = None):
    """Prove each retired version by entry, old content and last covered revision.

    A digest is not standing permission to remove a future copy or an independent
    write of the same bytes. Only committed replacements advance this boundary.
    """
    if shelf.manifest.schema != MANAGED_SCHEMA:
        return {}, [], set()
    with ledger(shelf.root) as db:
        grants = {(e, c): r for e, c, r in db.execute("SELECT * FROM retained")}
        queued = db.execute("SELECT * FROM edits ORDER BY rowid LIMIT ?", (limit,)).fetchall()
    current = {item.entry.entry_id: item.entry.cas_id for item in found.entries}
    related = {current[e] for e in selected}
    related.update(old for _, entry, old, *_ in queued if entry in selected)
    if drop:
        for item in found.snapshots:
            if item.view.snapshot.snapshot_id == drop:
                related.update(row["cas_id"] for row in item.view.manifest["entries"])
    finished = []
    unsettled = set()
    for operation, entry, content, digest, revision in queued:
        if (selected or drop) and entry not in selected and content not in related:
            continue
        outcome = namespace_operation(shelf._handle, operation)
        finished.append(operation)
        if outcome.state in ("unknown", "rejected"):
            continue
        if outcome.state == "retired":
            # An earlier batch can have retired the request that wrote a value
            # selected in that batch. Its own prior value may still be queued.
            result = replay(shelf, operation, digest=digest)
        elif (
            outcome.state == "committed"
            and outcome.result
            and entry in outcome.result.affected_entry_ids
        ):
            result = outcome.result
        else:
            raise _recovery()
        if (
            result.kind != "replace-content"
            or (outcome.state == "committed" and result.request_fingerprint != digest)
            or result.revision_before != revision
        ):
            raise _recovery()
        key = entry, content
        unsettled.add(content)
        grants[key] = max(grants.get(key, 0), revision)
    return (
        {
            key: revision
            for key, revision in grants.items()
            if key[0] in current and (key[0] in selected or current[key[0]] != key[1])
        },
        finished,
        unsettled,
    )


def _protected(
    shelf: Shelf,
    found,
    grants,
    selected: set[str],
    drop: str | None = None,
    *,
    unsettled: set[str] | None = None,
):
    """Account for every surviving historical writer of the candidate bytes.

    Castle also protects current entries, including logically deleted ones,
    and snapshot members. An ambiguous multi-entry write stays protected.
    """
    candidates = {content for _, content in grants}
    files = {item.entry.entry_id: item.entry for item in found.entries if item.entry.cas_id}
    replacements = {rev: (entry, source) for (entry, source), rev in grants.items()}
    protected = set()
    hidden = set()
    for dep in found.dependencies:
        if dep.owner_kind != "operation" or dep.cas_id not in candidates:
            continue
        status = namespace_operation(shelf._handle, dep.owner_id)
        result = status.result
        if status.state != "committed" or result is None:
            # A refused request can mention the former bytes. It never
            # acquired an independent right to serve that version.
            hidden.add((dep.owner_id, dep.cas_id))
            continue
        covered = {
            entry
            for entry in result.affected_entry_ids
            if entry in selected or grants.get((entry, dep.cas_id), -1) >= result.revision_after
        }
        retired = bool(covered) and len(covered) == len(result.affected_entry_ids)
        if result.kind == "import-folder" and files.keys() & covered and not retired:
            # A single receipt covers all the imported files. The first
            # verified replacement of a sibling identifies its original bytes
            # only if every revision since import is accounted for. Stop at
            # the first gap and use a read-only Castle proposal if ambiguous.
            siblings = (set(result.affected_entry_ids) & files.keys()) - covered
            revision = result.revision_after
            original = {}
            while revision in replacements:
                entry, prior = replacements[revision]
                original.setdefault(entry, prior)
                revision += 1
            retired = all(
                (key in original and original[key] != dep.cas_id)
                or (
                    files[key].changed_revision == result.revision_after
                    and files[key].cas_id != dep.cas_id
                )
                for key in siblings
            )
            if not retired and unsettled is None:
                owners = (selected & files.keys()) | {
                    entry for entry, content in grants if content == dep.cas_id
                }
                # A hypothetical file selection must cover its links. Tables
                # have no content address and cannot own historical file bytes.
                owners.update(
                    item.entry.entry_id for item in found.entries if item.entry.kind == "table"
                )
                proposal = propose_cleanup(
                    shelf._handle,
                    str(uuid.uuid4()),
                    exclusive=True,
                    entry_ids=tuple(sorted(owners)),
                    snapshot_actions=_snapshots(found, owners, drop)[0],
                )
                retired = (
                    proposal.request is not None
                    and dep.cas_id in proposal.request.args["selection"]["content_ids"]
                )
            elif not retired and dep.cas_id in unsettled:
                # Reads never scan the store to disambiguate receipts. Only
                # the batch can establish the surviving historical claims.
                hidden.add((dep.owner_id, dep.cas_id))
        if retired:
            hidden.add((dep.owner_id, dep.cas_id))
        elif result.kind in ("create-file", "replace-content", "import-folder"):
            protected.add(dep.cas_id)
    return protected, hidden


def hidden(shelf: Shelf, found) -> set[tuple[str, str]]:
    """Suppress a superseded operation's reference, never its independent copies."""
    grants, _, unsettled = _grants(shelf, found, set(), limit=-1)
    return _protected(shelf, found, grants, set(), unsettled=unsettled)[1]


def _fingerprint(request: MutationRequest) -> str:
    # The released Castle namespace request fingerprint, on the normalized curation.
    value = asdict(request)
    value.pop("operation_id")
    value["schema"] = "castle.namespace_fingerprint.v1"
    return hashlib.sha256(canonical_bytes(value)).hexdigest()


def _settle_staging(shelf: Shelf) -> None:
    """Older receipts could outlive temporary inputs and unpublished checkpoints."""
    stage = shelf.palace_store / EXCISION_PARTIAL
    scratch = shelf._current_binding().scratch_root
    try:
        work = _work_root(scratch)
        staged = stage.exists(follow_symlinks=False) or (work.exists() and any(work.iterdir()))
        if reason := _custody(shelf):
            if staged:
                raise ConsumerError(reason, stage="history", effect="recovery-required")
            return
        if staged:
            with writer(shelf.root):
                _local(shelf, exclusive=True)
                stage.unlink(missing_ok=True)
                discard_work(scratch, shelf.mirror_root)
        # Retry even if an earlier unlink succeeded but its flush failed.
        sync_directory(shelf.palace_store)
        if work.exists():
            # The previous converter can have removed its last child without syncing.
            sync_directory(work)
        if scratch.exists():
            sync_directory(scratch)
    except OSError as error:
        raise _recovery() from error


def replay(
    shelf: Shelf,
    operation: str,
    request: MutationRequest | None = None,
    *,
    digest: str | None = None,
) -> MutationResult:
    """Only the public request digest survives, never a name, content ID or payload."""
    row = None
    if shelf.manifest.schema == MANAGED_SCHEMA:
        with ledger(shelf.root) as db:
            row = db.execute(
                "SELECT kind,fingerprint,binding,rev_before,rev_after FROM retired "
                "WHERE operation=?",
                (operation,),
            ).fetchone()
    if row is None:
        raise ConsumerError("namespace-operation-retired", stage="curation")
    kind, fingerprint, binding, before, after = row
    original = StoreIdentity(**json.loads(binding))
    if digest is not None and fingerprint != digest:
        raise _recovery()
    if request and _fingerprint(replace(request, expected_cas=original)) != fingerprint:
        raise ConsumerError("namespace-operation-conflict", stage="curation")
    if kind in DELETE_KINDS:
        _settle_staging(shelf)
    return MutationResult(
        shelf._namespace_id, operation, None, kind, before, after, [], None, shelf._cas
    )


def _receipt(result: MutationResult) -> list:
    return [
        result.operation_id,
        result.kind,
        result.request_fingerprint,
        json.dumps(asdict(result.cas_binding)),
        result.revision_before,
        result.revision_after,
    ]


def receipts(shelf: Shelf, operations) -> list[list]:
    records = []
    for operation in operations:
        outcome = namespace_operation(shelf._handle, operation)
        if outcome.state == "committed" and outcome.result is not None:
            records.append(_receipt(outcome.result))
    return records


def preserve_creations(shelf: Shelf, retiring: Collection[str], selected: Collection[str]) -> None:
    """Finish earlier commits before retirement scrubs an independent copy's evidence."""
    from biblios.derived import VOLATILE_NAME, VolatileStore

    if not retiring or not (shelf.palace_store / VOLATILE_NAME).is_file():
        return
    with closing(VolatileStore(shelf.palace_store)) as volatile:
        pending = volatile.conn.execute(
            "SELECT operation_id, entry_id, cas_id FROM creation_intents"
        )
        survivors: dict[str, list[tuple[str, str]]] = {}
        operations, removed = set(retiring), set(selected)
        for operation, entry, content in pending:
            if operation in operations and entry not in removed:
                survivors.setdefault(operation, []).append((entry, content))
        for operation, entries in survivors.items():
            outcome = namespace_operation(shelf._handle, operation)
            if outcome.state == "rejected":
                continue
            if outcome.state != "committed" or outcome.result is None:
                raise _recovery()
            if not volatile.recover_grant(outcome.result):
                live = shelf._live()
                if any(e in live and live[e].cas_id == c for e, c in entries):
                    raise ConsumerError("creation-replay-required", stage="history")


def external(binding, document: dict) -> None:
    """Settle only the versions selected by the explicit owner, also on recovery."""
    from biblios.shelf import MANIFEST_NAME, ShelfManifest

    if "removed_entries" not in document:
        return
    root = binding.root.resolve()
    successor = str(Path(document["successor_root"]).resolve().relative_to(root))
    predecessor = str(binding.castle_root.resolve().relative_to(root))
    with ledger(binding.root, write=True) as db:
        namespace, path, intent = _state(db, binding.shelf_id)
        if namespace != binding.namespace_id or path not in {predecessor, successor} or intent:
            raise _recovery()
        for table in ("edits", "retained"):
            db.executemany(
                f"DELETE FROM {table} WHERE entry=?", ((v,) for v in document["removed_entries"])
            )
            db.executemany(
                f"DELETE FROM {table} WHERE content=?", ((v,) for v in document["content_ids"])
            )
        db.executemany("INSERT OR IGNORE INTO retired VALUES(?,?,?,?,?,?)", document["receipts"])
        db.execute("UPDATE owner SET castle=?,failure=NULL", (successor,))
    _publish(root, ShelfManifest.read(root / MANIFEST_NAME))


def _snapshots(found, selected: set[str], drop: str | None) -> tuple[tuple[dict, ...], list[str]]:
    from biblios.history import SnapshotAction

    actions = []
    manifests = []
    for item in found.snapshots:
        snapshot = item.view.snapshot
        if snapshot.snapshot_id == drop:
            if not item.live:
                raise ConsumerError("namespace-snapshot-missing", stage="curation")
            manifests.append(snapshot.cas_id)
            actions.append(SnapshotAction(snapshot.snapshot_id, "drop").mapping())
            continue
        members = item.view.manifest["entries"]
        remove = tuple(row["entry_id"] for row in members if row["entry_id"] in selected)
        # A directory in a historical snapshot may own a file that has since moved.
        if any(row["parent_id"] in selected and row["entry_id"] not in selected for row in members):
            raise ConsumerError("snapshot-member-retained", stage="history")
        actions.append(SnapshotAction(snapshot.snapshot_id, "replace", remove).mapping())
    if drop and not manifests:
        raise ConsumerError("namespace-snapshot-missing", stage="curation")
    return tuple(actions), manifests


def _targets(shelf: Shelf, found, request: MutationRequest) -> tuple[set[str], str | None]:
    if request.kind == "delete-snapshot":
        return set(), request.args["snapshot_id"]
    entry_id = request.args["entry_id"]
    live = {item.entry.entry_id: item.entry for item in found.entries if item.live}
    entry = live.get(entry_id)
    if entry is None:
        raise ConsumerError("namespace-entry-missing", stage="curation")
    if entry_id == shelf._root_id:
        raise ConsumerError("namespace-root-immutable", stage="curation")
    if request.kind == "delete-subtree" and entry.kind != "directory":
        raise ConsumerError("namespace-kind-mismatch", stage="curation")
    selected = set(shelf._subtree(entry_id, live))
    if len(selected) > 1 and request.kind == "delete-entry":
        raise ConsumerError("namespace-directory-not-empty", stage="curation")
    if any(not i.live and i.entry.parent_id in selected for i in found.entries):
        raise ConsumerError("historical-members-retained", stage="history")
    if shelf._table_store:
        tables = tuple(key for key in selected if live[key].kind == "table")
        if tables:
            selected.update(source.linked_files(shelf._handle, tables))
    return selected, None


def _release_candidates(shelf: Shelf, row: source.Row) -> tuple[set[str], set[str]]:
    """Resolve last links and literal references while the row still exists.

    Castle refuses selected content addresses anywhere in its retained
    image, including folded entry names and literal strings. The preview
    has to omit the whole owning table to release a linked file. Check
    the omitted survivors here, leaving the rest to Castle. A quoted hash
    can veto deletion even when it names no link. Missing a literal would
    instead strand disposal after the irreversible row commit. Only live
    links determine ownership. The preview never authorizes an erasure.
    """
    selected = {link.entry_id for link in row.attachments}
    if not selected:
        return set(), set()
    selected.intersection_update(source.linked_files(shelf._handle, (row.table_id,)))
    quoted = set()

    def inspect(value) -> None:
        quoted.update(re.findall(r"sha256:[a-f0-9]{64}", json.dumps(value, ensure_ascii=False)))

    entry = shelf._entry(row.table_id)
    inspect(asdict(entry))
    inspect(unicodedata.normalize("NFC", entry.name.casefold()))
    inspect(asdict(source.get_table(shelf._handle, row.table_id)))
    after = None
    while selected:
        page = source.select(shelf._handle, row.table_id, after=after, limit=_BATCH)
        for other in page.rows:
            if other.row_id != row.row_id:
                selected.difference_update(link.entry_id for link in other.attachments)
                inspect(other.values)
        after = page.after
        if after is None:
            break
    return selected, quoted


def _erasure(shelf: Shelf):
    if shelf._table_store:
        with ledger(shelf.root) as db:
            return db.execute("SELECT operation,tid,key,token FROM row_erase").fetchone()
    return None


def _finish_erasure(shelf: Shelf, intent, fresh: source.Row | None = None) -> None:
    """The source receipt and release list, never the preview, grant disposal."""
    from biblios import history, row_index

    op, tid, key, token = intent
    receipt = source.row_operation(shelf._handle, op)
    if receipt is not None:
        if not receipt.redacted:
            raise _recovery()
        files = set(source.released_files(shelf._handle, op))
        if files:
            _batch(shelf, None, files=files, token=token)
            if source.released_files(shelf._handle, op):
                raise _recovery()
        # On recovery, even an empty path could still require compaction.
        if fresh is None or not row_index.undiscovered(shelf, fresh):
            history._retire_index(shelf.local_binding(), [], rows=[row_index.path(tid, key)])
        (shelf.palace_store / "consumer-readable.json").unlink(missing_ok=True)
        sync_directory(shelf.palace_store)
    with ledger(shelf.root, write=True) as db:
        if receipt is not None:
            db.execute("DELETE FROM row_state WHERE tid=? AND key=?", (tid, key))
        db.execute("DELETE FROM row_erase WHERE operation=?", (op,))


def erase_row(shelf: Shelf, request: source.RowWrite) -> source.RowReceipt:
    """Called only for a fresh operation under the source mutex."""
    with writer(shelf.root):
        _local(shelf, exclusive=True)
        if _erasure(shelf):
            raise ConsumerError("cleanup-pending", stage="history")
        row = source.get_row(
            shelf._handle, request.table_id, request.row_id, if_version=request.if_version
        )
        files, quoted = _release_candidates(shelf, row)
        token = str(uuid.uuid4())
        if files:
            _batch(shelf, None, files=files, token=token, preview=(row.table_id, quoted))
        intent = (request.operation_id, row.table_id, source.row_key(row.row_id), token)
        with _reservation(shelf) as db:
            db.execute("INSERT INTO row_erase VALUES(?,?,?,?)", intent)
        try:
            result = source.write(shelf._handle, request)
            _finish_erasure(shelf, intent, row)
            return result
        except BaseException as error:
            if (
                isinstance(error, NamespaceError)
                and error.effect == "none"
                and not shelf._handle.closed
            ):
                if source.row_operation(shelf._handle, request.operation_id) is None:
                    _finish_erasure(shelf, intent)
                    raise
            shelf.close()
            if not isinstance(error, Exception):
                raise
            raise _recovery() from error


def _reserve_removal(shelf: Shelf, document: dict) -> None:
    """Pin the public selection. A background batch has no request of its own."""
    from biblios.derived import VolatileStore

    for operation, kind, digest, binding, before, after in document["receipts"]:
        if operation != document["operation_id"]:
            continue
        if (
            kind not in DELETE_KINDS
            or not isinstance(digest, str)
            or not re.fullmatch("[0-9a-f]{64}", digest)
            or json.loads(binding) != document["expected"]
            or before != document["revision"]
            or after != before + 1
        ):
            raise _recovery()
        with closing(VolatileStore(shelf.palace_store)) as volatile:
            volatile.record_request(operation, digest)


def _batch(
    shelf: Shelf,
    request: MutationRequest | None,
    *,
    files: set[str] | None = None,
    token: str | None = None,
    preview: tuple[str, set[str]] | None = None,
) -> MutationResult | None:
    """One whole-store decision. A deletion also settles queued edits of its members."""
    from biblios import history

    _local(shelf, exclusive=True)
    if request and request.expected_revision != shelf.revision:
        raise ConsumerError("namespace-revision-conflict", stage="curation")
    found = shelf._read("inventory-excision", {})
    selected, drop = _targets(shelf, found, request) if request else (files or set(), None)
    if files and not files <= {item.entry.entry_id for item in found.entries if item.live}:
        raise _recovery()
    grants, finished, _ = _grants(
        shelf, found, selected, limit=-1 if request or files else _BATCH, drop=drop
    )
    if not files and request is None and not finished:
        return None
    protected, _ = _protected(shelf, found, grants, selected, drop)
    available = set(found.content_ids)
    pairs: dict[str, set[str]] = {}
    for entry, content in grants:
        if entry not in selected:
            pairs.setdefault(entry, set()).add(content)
    obsolete = {content for _, content in grants if content in available} - protected

    token = request.operation_id if request else token or str(uuid.uuid4())
    proposed_entries = selected | {preview[0]} if preview else selected
    actions, manifests = _snapshots(found, proposed_entries, drop)
    obsolete.update(manifests)
    proposed = None
    if selected or obsolete:
        proposal = propose_cleanup(
            shelf._handle,
            token,
            exclusive=True,
            entry_ids=tuple(sorted(proposed_entries)),
            replaced_content_ids=tuple(sorted(obsolete)),
            snapshot_actions=actions,
        )
        if proposal.conflicting_content_ids:
            raise ConsumerError("namespace-dependency-conflict", stage="history")
        proposed = proposal.request
    if (request or files) and not proposed:
        raise ConsumerError("cleanup-selection-unavailable", stage="history")
    selection = proposed.args["selection"] if proposed else {}
    if set(selection.get("entry_ids", ())) != proposed_entries or selection.get(
        "metadata_entry_ids"
    ):
        raise ConsumerError("historical-members-retained", stage="history")
    contents = selection.get("content_ids", [])
    binding = shelf.local_binding()
    history._require_settled(binding, entries=None if proposed else pairs)
    retiring = set(selection.get("operation_ids", []))
    records = receipts(shelf, sorted(retiring))
    imports = {operation for operation, kind, *_ in records if kind == "import-folder"}
    if imports:
        # A shared import can be the last historical reference for a sibling.
        # Only a verified later batch may take responsibility for that version.
        orphaned = {
            dep.cas_id
            for dep in found.dependencies
            if dep.owner_kind == "operation" and dep.owner_id in imports
        } - set(contents)
        orphaned.difference_update(
            item.entry.cas_id for item in found.entries if item.entry.entry_id not in selected
        )
        survivors = {
            op.operation_id for op in found.operations if op.state == "committed"
        } - retiring
        orphaned.difference_update(
            dep.cas_id
            for dep in found.dependencies
            if dep.owner_kind == "operation" and dep.owner_id in survivors
        )
        if orphaned:
            queued, _, _ = _grants(shelf, found, set(), limit=-1)
            pending = {key: rev for key, rev in queued.items() if key[1] in orphaned}
            kept, _ = _protected(shelf, found, pending, selected, drop)
            if kept or orphaned - {content for _, content in pending}:
                raise ConsumerError("historical-members-retained", stage="history")
    if preview:
        if preview[1].intersection(contents):
            raise ConsumerError("namespace-dependency-conflict", stage="history")
        return None
    preserve_creations(shelf, retiring, selected)
    issued = None
    if request:
        issued = MutationResult(
            shelf._namespace_id,
            token,
            _fingerprint(request),
            request.kind,
            request.expected_revision,
            request.expected_revision + 1,
            sorted(selected),
            None,
            shelf._cas,
        )
        records.append(_receipt(issued))
    recorded = history._content_entries(binding, contents, selected)
    doc = {
        **_intent(shelf, token),
        "cutover": proposed is not None,
        "entry_ids": sorted(selected),
        "table_ids": sorted(
            item.entry.entry_id
            for item in found.entries
            if item.entry.kind == "table" and item.entry.entry_id in selected
        ),
        "content_ids": contents,
        "retained_entries": sorted(set(recorded) | set(pairs)),
        "pairs": {key: sorted(value) for key, value in pairs.items()},
        "finished": finished,
        "retained": [
            [entry, content, revision]
            for (entry, content), revision in grants.items()
            if entry not in selected and content in available and content not in contents
        ],
        "receipts": records,
    }
    if request:
        _reserve_removal(shelf, doc)
    _record_intent(shelf, doc)
    aborted = False
    try:
        if proposed:
            successor = _location(shelf.root, "castle-" + token)
            try:
                result = execute_cleanup(
                    shelf._handle,
                    proposed,
                    {"predecessor_root": binding.castle_root, "successor_root": successor},
                    exclusive=True,
                )
            except NamespaceError as error:
                if error.effect == "none" and not shelf._handle.closed:
                    abort_reservation(shelf.root, doc)
                    aborted = True
                    raise ConsumerError(error.code, stage="history") from error
                raise
            _install(shelf, successor, result.cas_binding)
        _complete(shelf, doc)
        return replace(issued, cas_binding=shelf._cas) if issued else None
    except BaseException as error:
        if aborted:
            raise
        # No read or mutation may pass this facade after uncertain disposition.
        shelf.close()
        if not isinstance(error, Exception):
            raise
        raise _recovery() from error


def _install(shelf: Shelf, path: Path, expected: StoreIdentity) -> None:
    from biblios.shelf import NAMESPACE_LOCK

    ns = shelf.namespace_root
    handle = open_namespace(ns, path, LocalSession(ns, path, shelf.root / NAMESPACE_LOCK))
    try:
        info = handle.info()
        if info.namespace_id != shelf._namespace_id or info.cas != expected:
            raise _recovery()
        shelf._handle = handle
        shelf._cas = info.cas
        if shelf._layout:
            shelf._layout = replace(shelf._layout, castle_root=path, expected_cas=info.cas)
    except BaseException:
        handle.close()
        raise


def _complete(shelf: Shelf, doc: dict) -> None:
    from biblios.history import _finish

    if doc.get("cutover", True):
        result = namespace_operation(shelf._handle, doc["operation_id"])
        if (
            result.state != "retired"
            or result.result is None
            or result.result.kind != "excise"
            or result.result.cas_binding != shelf._cas
            or result.result.revision_before != doc["revision"]
        ):
            raise _recovery()
    binding = shelf.local_binding()
    if "local_digest" in doc:
        # Explicit disposition updates the owner ledger itself, using the
        # predecessor path even when the successor was already recorded.
        original = replace(binding, castle_root=_location(shelf.root, doc["predecessor"]))
        _finish(original, doc, shelf._cas.epoch_id)
        return
    shelf.manifest = _publish(shelf.root, shelf.manifest)
    _finish(binding, doc, shelf._cas.epoch_id)
    _check_artifacts(binding)
    # A completed caller transition belongs to its original epoch. A later
    # authorized local cutover supersedes that marker, never a pending one.
    marker = shelf.palace_store / EXCISION_NAME
    if doc["cutover"] and marker.exists():
        record = json.loads(marker.read_text())
        if record["state"] != "complete" or record["epoch_id"] != doc["expected"]["epoch_id"]:
            raise _recovery()
        marker.unlink()
        sync_directory(marker.parent)
    with ledger(shelf.root, write=True) as db:
        if _state(db, shelf.shelf_id)[2] != doc:
            raise _recovery()
        for tid in doc.get("table_ids", ()):
            db.execute("DELETE FROM row_state WHERE tid=?", (tid,))
            db.execute("DELETE FROM row_cursor WHERE tid=?", (tid,))
        db.executemany("DELETE FROM edits WHERE operation=?", ((v,) for v in doc["finished"]))
        db.executemany("DELETE FROM edits WHERE content=?", ((v,) for v in doc["content_ids"]))
        db.execute("DELETE FROM retained")
        db.executemany("INSERT INTO retained VALUES(?,?,?)", doc["retained"])
        db.executemany("INSERT INTO retired VALUES(?,?,?,?,?,?)", doc["receipts"])
        db.execute("UPDATE owner SET castle=?,intent=NULL,failure=NULL", (shelf.castle_root.name,))


@contextmanager
def writer(root: Path, *, palace: Path | None = None) -> Iterator[None]:
    # Called under the stable shelf lock. Never wait for an indexer holding the
    # writer and waiting for that same lock to finish a provider call.
    from biblios.shelf import PALACE_DIR

    if palace is None:
        palace = root / PALACE_DIR
    _fixed_paths(root, palace)
    try:
        with writer_lock(palace, operation="shelf cleanup", timeout=0):
            yield
    except WriterLockTimeout as error:
        raise ConsumerError("writer-busy", stage="history") from error


def remove(shelf: Shelf, request: MutationRequest) -> MutationResult:
    with shelf._mutex:
        shelf._refuse_if_sealed()
        if reason := _custody(shelf):
            raise ConsumerError(reason, stage="history")
        with writer(shelf.root):
            try:
                result = _batch(shelf, request)
            except NamespaceError as error:
                raise ConsumerError(error.code, stage="history", effect=error.effect) from error
            if result is None:
                raise _recovery()
            return result


def recipe_digest(document: dict, binding: ShelfBinding | None = None) -> str:
    """Detect damage to immutable inputs, including caller-managed paths."""
    frozen = {
        k: v for k, v in document.items() if k not in {"local_digest", "external_digest", "kept"}
    }
    if binding is not None:
        frozen["binding"] = {
            k: str(v) if isinstance(v, Path) else v for k, v in asdict(binding).items()
        }
    return hashlib.sha256(canonical_bytes(frozen)).hexdigest()


def restore_marker(path: Path, previous: dict | None) -> None:
    if previous is not None:
        save_checkpoint(path, previous, stage="history")
        return
    path.unlink()
    sync_directory(path.parent)


def recover_predecessor(
    namespace: Path,
    predecessor: Path,
    session: AuthorizedSession,
    expected: StoreIdentity,
    *,
    publication: str | None = None,
) -> NamespaceHandle | None:
    """A failed first intent write can leave only Castle's storage failure flag."""
    if read_store_identity(predecessor) != expected:
        raise _recovery()
    try:
        recovered = recover_namespace(namespace, predecessor, session, None)
    except NamespaceError as error:
        # Ordinary recovery refuses a prepared excision. Only Castle's
        # cutover protocol can decide it.
        if publication is None and error.code == "namespace-storage-recovery-required":
            return None
        raise
    if recovered.cas_binding != expected or any(
        op != publication for op in recovered.completed_operation_ids
    ):
        raise _recovery()
    # The caller must still prove the original request and admission.
    return open_namespace(namespace, predecessor, session)


def recover(root: Path, manifest: ShelfManifest) -> None:
    """Resume only the exact locally authorized transition. Never guess a root."""
    from biblios.shelf import NAMESPACE_DIR, NAMESPACE_LOCK, Shelf

    if manifest.schema != MANAGED_SCHEMA and not (root / _LEDGER).exists():
        return
    # SQLite needs a writable connection to roll back an interrupted ledger
    # transaction before the first read. A sealed reader must never do so.
    with ledger(root, write=manifest.mode == "dynamic") as db:
        if not _initialized(db, manifest):
            return
        namespace, leaf, doc = _state(db, manifest.shelf_id)
    marker = root / "palace" / EXCISION_NAME
    explicit = doc is None
    publication = not explicit and "publication" in doc
    if explicit:
        if manifest.mode != "dynamic" or not marker.exists():
            return
        _check_path(marker)
        try:
            doc = json.loads(marker.read_text())
        except (OSError, ValueError) as error:
            raise _recovery() from error
        if not isinstance(doc, dict):
            raise _recovery()
        if doc.get("state") != "pending" or "local_digest" not in doc:
            return
        if recipe_digest(doc) != doc["local_digest"]:
            raise _recovery()
        successor = Path(doc["successor_root"])
        if successor.parent != root or leaf not in {doc["predecessor"], successor.name}:
            raise _recovery()
    else:
        if publication:
            if not doc.get("local"):
                raise _recovery()
        elif "local_digest" in doc:
            raise _recovery()
        if doc["predecessor"] != leaf:
            raise _recovery()
        successor = root / ("castle-" + doc["operation_id"])
    if manifest.mode != "dynamic" or (
        doc["namespace"] != namespace or doc["shelf"] != manifest.shelf_id
    ):
        raise _recovery()
    ns = root / NAMESPACE_DIR
    lock = root / NAMESPACE_LOCK
    predecessor = _location(root, doc["predecessor"])
    cutover = explicit or (not publication and doc["cutover"])
    expected = StoreIdentity(**doc["expected"])
    token = doc["operation_id"]
    with writer(root):
        for store in (ns, predecessor, root / "palace", root / "mirror", root / "scratch"):
            _check_tree(store)
        if cutover:
            if successor != _location(root, successor.name):
                raise _recovery()
            _check_tree(successor)
        _ready(root / "palace", root / "mirror")
        with ledger(root) as db:
            if _state(db, manifest.shelf_id) != (namespace, leaf, None if explicit else doc):
                raise _recovery()
        if explicit and json.loads(marker.read_text()) != doc:
            raise _recovery()
        # Ordinary admission can prove the process stopped before Castle
        # reserved the operation. A refusal is never evidence of that fact.
        original = None
        session = LocalSession(ns, predecessor, lock)
        try:
            original = open_namespace(ns, predecessor, session)
        except NamespaceError as error:
            if error.code == "namespace-storage-recovery-required" and (
                publication or (cutover and not successor.exists())
            ):
                original = recover_predecessor(
                    ns, predecessor, session, expected, publication=token if publication else None
                )
            elif publication and error.code == "namespace-coordinator-busy":
                raise
            elif not cutover:
                raise _recovery() from None
        if original is not None:
            with Shelf(root, manifest, original) as shelf:
                if publication:
                    _finish_publication(shelf, doc)
                    return
                if (
                    shelf._namespace_id != namespace
                    or shelf._cas != expected
                    or shelf.revision != doc["revision"]
                ):
                    raise _recovery()
                if not cutover:
                    _complete(shelf, doc)
                elif (
                    leaf == predecessor.name
                    and not successor.exists()
                    and namespace_operation(original, token).state == "unknown"
                ):
                    if not explicit:
                        # Older directories kept the fingerprint only in this intent.
                        _reserve_removal(shelf, doc)
                    abort_reservation(root, doc, marker if explicit else None)
                else:
                    raise _recovery()
                return
        result = recover_namespace(
            ns,
            predecessor,
            LocalSession(ns, predecessor, lock),
            {
                "predecessor_root": predecessor,
                "successor_root": successor,
                "operation_id": token,
                "expected_predecessor": expected,
                "action": "resume",
            },
        )
        handle = open_namespace(ns, successor, LocalSession(ns, successor, lock))
        with Shelf(root, manifest, handle) as shelf:
            if shelf._namespace_id != namespace or shelf._cas != result.cas_binding:
                raise _recovery()
            _complete(shelf, doc)


def _pending_files(shelf: Shelf) -> bool:
    with ledger(shelf.root) as db:
        return bool(db.execute("SELECT 1 FROM edits LIMIT 1").fetchone())


def _attempt(shelf: Shelf) -> None:
    try:
        with writer(shelf.root):
            if intent := _erasure(shelf):
                _local(shelf, exclusive=True)
                _finish_erasure(shelf, intent)
            if shelf._table_store:
                from biblios import row_index

                row_index.prune(shelf, _BATCH)
                with ledger(shelf.root, write=True) as db:
                    db.execute("UPDATE owner SET failure=NULL")
            if not shelf._table_store or _pending_files(shelf):
                _batch(shelf, None)
    except Exception as error:
        code = (
            error.code if isinstance(error, (ConsumerError, NamespaceError)) else "cleanup-failed"
        )
        if code not in _BUSY:
            with ledger(shelf.root, write=True) as db:
                db.execute("UPDATE owner SET failure=?", (code,))
        if isinstance(error, ConsumerError):
            raise
        raise ConsumerError(code, stage="history", effect="recovery-required") from error


def drain(shelf: Shelf) -> CleanupStatus:
    """Synchronously finish the work present at admission, or raise a typed refusal."""
    with shelf._mutex:
        shelf._refuse_if_sealed()
        while (current := status(shelf)).pending:
            if reason := _custody(shelf):
                raise ConsumerError(reason, stage="history")
            _attempt(shelf)
        _settle_staging(shelf)
        return current


def wake(shelf: Shelf) -> None:
    """Coalesce from the first edit. A busy reader/writer defers one batch."""
    if (
        shelf._closed
        or shelf._handle.read_only
        or _custody(shelf)
        or shelf.sealed
        or shelf._cleanup_timer is not None
    ):
        return

    def work() -> None:
        with shelf._mutex:
            shelf._cleanup_timer = None
            if shelf._closed or shelf.sealed:
                return
            try:
                if not status(shelf).pending:
                    return
                _attempt(shelf)
                if status(shelf).pending:
                    wake(shelf)
            except ConsumerError as error:
                if error.code in _BUSY:
                    wake(shelf)

    timer = threading.Timer(_DELAY, work)
    timer.daemon = True
    shelf._cleanup_timer = timer
    timer.start()


def _recover_journals(shelf: Shelf) -> None:
    """Let SQLite undo a spilled transaction before even the first index read."""
    if shelf.sealed or shelf._handle.read_only:
        return
    databases = [
        db
        for db in _stores(shelf.palace_store)
        if db.with_name(db.name + "-journal").exists(follow_symlinks=False)
    ]
    if not databases:
        return
    # A leftover journal is only a reason to check. SQLite tests its header
    # and locks before rollback. Never erase a sidecar or open a missing store.
    with shelf._mutex, writer(shelf.root, palace=shelf.palace_store):
        for db in databases:
            try:
                if not db.is_file():
                    raise ConsumerError(
                        "index-missing", stage="binding", effect="recovery-required"
                    )
                with closing(write_database(db, timeout=0)) as conn:
                    conn.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone()
                sync_directory(db.parent)
            except (sqlite3.Error, OSError) as error:
                raise ConsumerError(
                    "index-unreadable", stage="binding", effect="recovery-required"
                ) from error


def resume(shelf: Shelf) -> None:
    if shelf._layout is None:
        from biblios.binding import validate_disposition

        validate_disposition(shelf.palace_store, shelf._cas.epoch_id)
    _recover_journals(shelf)
    if shelf.manifest.schema != MANAGED_SCHEMA and not (shelf.root / _LEDGER).exists():
        return
    with shelf._mutex:
        writable = not shelf.sealed and not shelf._handle.read_only
        with ledger(shelf.root, write=writable and _custody(shelf) is None) as db:
            if not _initialized(db, shelf.manifest):
                return
            namespace, path, intent = _state(db, shelf.shelf_id)
            if namespace != shelf._namespace_id or path != str(
                shelf.castle_root.resolve().relative_to(shelf.root)
            ):
                raise _recovery()
            shelf._table_store = has_tables(db)
        if intent:
            if not writable or "publication" not in intent:
                raise _recovery()
            with writer(shelf.root, palace=shelf.palace_store):
                _finish_publication(shelf, intent)
        if shelf.manifest.schema != MANAGED_SCHEMA:
            return
        if intent := _erasure(shelf):
            try:
                with writer(shelf.root):
                    _local(shelf, exclusive=True)
                    _finish_erasure(shelf, intent)
            except (ConsumerError, NamespaceError) as error:
                # The row receipt has already released the last-owned attachments.
                # Never return a facade that could download one during disposal.
                raise _recovery() from error
        if status(shelf).pending:
            wake(shelf)


@contextmanager
def locked(shelf: Shelf, control: CallControl | None, stage: Stage) -> Iterator[None]:
    """Bound waiting for a running cutover without holding the lock over a callback."""
    lock = shelf._mutex
    if control is None or (control.deadline is None and control.cancelled is None):
        with lock:
            yield
        return
    if not lock.acquire(blocking=False):
        while True:
            control.check(stage)
            wait = 0.05
            if control.deadline is not None:
                wait = min(wait, max(0.0, control.deadline - time.monotonic()))
            if lock.acquire(timeout=wait):
                break
    try:
        yield
    finally:
        lock.release()


@contextmanager
def searching(shelf: Shelf, control: CallControl | None = None) -> Iterator[None]:
    """A Palace snapshot can span scoring. Never compact underneath one."""
    with locked(shelf, control, "search"):
        if shelf._closed:
            raise ConsumerError("closed", stage="search")
        shelf._searches += 1
    try:
        yield
    finally:
        with shelf._mutex:
            shelf._searches -= 1
