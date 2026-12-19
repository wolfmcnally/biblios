"""Seal a shelf into a static artifact, verify one, and unseal it again.

The Castle snapshot commits the seal. Under exclusive ownership a pending request
fences admission until its outcome is known and the matching generation published.
The record precedes the sealed manifest. A fresh owner can finish either publication
without taking another snapshot. Unsealing commits at the dynamic manifest.
It changes the journals and retires the old record only after that point.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any

from castle.namespace import (
    MutationRequest,
    MutationResult,
    NamespaceError,
    SnapshotRecord,
    execute_namespace,
    namespace_operation,
    open_namespace,
    recover_namespace,
)
from castle.store_state import StoreIdentity, read_store_identity

from biblios import cleanup, row_index
from biblios.control import ConsumerError, durable_writes, save_checkpoint, sync_directory
from biblios.errors import BibliosError, IndexLagError
from biblios.progress import (
    diagnose,
    read_only_index,
    store_built,
    write_watermark,
)
from biblios.shelf import (
    MANIFEST_NAME,
    SEAL_NAME,
    SEAL_PENDING,
    Shelf,
    ShelfManifest,
    _now,
    _open_existing,
    _publish_text,
    _seal_pending,
    _session,
    _staged_path,
    require_identity,
)
from biblios.verify import VerifyReport

SEAL_SCHEMA = "biblios.seal/1"
_MANAGED_SEAL = "biblios.seal/2"
DIGESTED = (
    "shelf.json",
    "palace/index/chunks.sqlite",
    "palace/biblios.sqlite",
    "palace/meta/embedder.toml",
    "palace/watermark.json",
)
_TABLE_SEAL = "biblios.seal/3"
_DIGESTS = {
    SEAL_SCHEMA: DIGESTED,
    _MANAGED_SEAL: (*DIGESTED, cleanup._LEDGER),
    # Table writes deliberately do not advance the namespace revision.
    _TABLE_SEAL: (*DIGESTED, cleanup._LEDGER, "namespace/namespace.sqlite"),
}
_FIELDS = {"schema", "generation", "sealed_at", "snapshot", "sealed_revision", "digests"}
_SNAPSHOT_FIELDS = {"snapshot_id", "cas_id", "size", "captured_revision"}


@dataclass(frozen=True, slots=True)
class SealRecord:
    """What ``seal.json`` says: which snapshot and which bytes a receiver must find."""

    generation: int
    sealed_at: str
    snapshot: SnapshotRecord
    sealed_revision: int
    digests: dict[str, str]
    schema: str = SEAL_SCHEMA

    def to_mapping(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "generation": self.generation,
            "sealed_at": self.sealed_at,
            "snapshot": asdict(self.snapshot),
            "sealed_revision": self.sealed_revision,
            "digests": dict(self.digests),
        }

    @classmethod
    def from_mapping(cls, value: Any) -> SealRecord:
        if not isinstance(value, dict) or set(value) != _FIELDS:
            raise BibliosError(f"seal record does not carry the {SEAL_SCHEMA} fields")
        if not isinstance(value["schema"], str) or value["schema"] not in _DIGESTS:
            raise BibliosError(f"unsupported seal schema: {value['schema']!r}")
        snapshot = value["snapshot"]
        if not isinstance(snapshot, dict) or set(snapshot) != _SNAPSHOT_FIELDS:
            raise BibliosError("seal record carries a malformed snapshot")
        if not isinstance(value["digests"], dict) or set(value["digests"]) != set(
            _DIGESTS[value["schema"]]
        ):
            raise BibliosError("seal record does not digest the sealed files")
        for name in ("generation", "sealed_revision"):
            if type(value[name]) is not int:
                raise BibliosError(f"seal record {name} is not an integer")
        for name in ("size", "captured_revision"):
            if type(snapshot[name]) is not int:
                raise BibliosError(f"seal record snapshot {name} is not an integer")
        for name in ("snapshot_id", "cas_id"):
            if not isinstance(snapshot[name], str):
                raise BibliosError(f"seal record snapshot {name} is not a string")
        if not isinstance(value["sealed_at"], str):
            raise BibliosError("seal record sealed_at is not a string")
        digests = value["digests"]
        if any(not isinstance(k, str) or not isinstance(v, str) for k, v in digests.items()):
            raise BibliosError("seal record digests are not strings")
        return cls(
            generation=value["generation"],
            sealed_at=value["sealed_at"],
            snapshot=SnapshotRecord(**snapshot),
            sealed_revision=value["sealed_revision"],
            digests=dict(digests),
            schema=value["schema"],
        )

    @classmethod
    def read(cls, path: Path) -> SealRecord:
        try:
            return cls.from_mapping(json.loads(path.read_text()))
        except (OSError, ValueError, TypeError) as error:
            raise BibliosError(f"seal record unreadable: {path}: {error}") from error


def seal(shelf: Shelf) -> SealRecord:
    """Drain pending cleanup and seal only an indexed, settled shelf."""
    with shelf._mutex:
        if shelf.sealed:
            raise BibliosError(f"shelf {shelf.shelf_id} is already sealed")
        shelf._refuse_if_sealed()
        require_identity(shelf)
        if shelf._row_lock.locked() or shelf._row_worker is not None:
            raise BibliosError("stop row indexing before sealing")
        if any(table.pending for table in row_index.progress(shelf)):
            raise IndexLagError("rows are pending; reconcile before sealing")
        if shelf.cleanup_status().pending:
            shelf.drain_cleanup()
        _require_current(shelf)
        if shelf._searches:
            raise BibliosError("a search is running; seal after it returns")
        if not shelf._step_lock.acquire(blocking=False):
            raise BibliosError("a reconcile step is running; seal after it returns")
        try:
            with cleanup.writer(shelf.root):
                return _transition(shelf)
        finally:
            shelf._step_lock.release()


def _require_current(shelf: Shelf) -> None:
    if not store_built(shelf):
        raise BibliosError("the index has never been built; reconcile before sealing")
    status, _expected, _withheld = diagnose(shelf)
    if errors := row_index.problems(shelf):
        raise BibliosError(errors[0])
    if status.pending:
        raise IndexLagError(
            f"the index lags: {status.pending} pending, revision {status.revision}, "
            f"index at {status.searchable_revision}; reconcile before sealing"
        )
    if status.isolated:
        raise BibliosError(
            f"mirror-states-unsettled: {status.isolated} isolated mirror(s); repair or "
            "update them before sealing"
        )
    staging = shelf.chunks_db.parent / "build-staging"
    if staging.exists() and any(staging.iterdir()):
        raise BibliosError("an interrupted Palace build is staged; reconcile before sealing")


def _recovery() -> ConsumerError:
    return ConsumerError("seal-recovery-required", stage="binding", effect="recovery-required")


def _request(
    manifest: ShelfManifest, namespace: str, cas: StoreIdentity, revision: int, snapshot: str
) -> MutationRequest:
    # Bind the operation ID to both the Castle request and the one generation promised.
    if manifest.mode == "sealed":
        manifest = replace(manifest, mode="dynamic", generation=manifest.generation - 1)
    token = Shelf._request_id(
        snapshot,
        "seal",
        manifest=asdict(manifest),
        namespace=namespace,
        cas=asdict(cas),
        revision=revision,
    )
    return MutationRequest(namespace, cas, revision, token, "snapshot", {"snapshot_id": snapshot})


def _clear(root: Path) -> None:
    (root / SEAL_PENDING).unlink()
    sync_directory(root)


def _require_abort(shelf: Shelf, request: MutationRequest, state: str) -> None:
    """Unknown alone is inconclusive. Prove the predecessor and snapshot absence."""
    if (
        state not in ("unknown", "rejected")
        or shelf.sealed
        or shelf.revision != request.expected_revision
        or (shelf.root / SEAL_NAME).exists()
    ):
        raise _recovery()
    try:
        shelf._read("inspect-snapshot", request.args)
    except NamespaceError as error:
        if error.code != "namespace-entry-missing":
            raise
    else:
        raise _recovery()


def _transition(shelf: Shelf) -> SealRecord:
    """Write the intent before dispatch. Only Castle decides the outcome."""
    root = shelf.root
    if _seal_pending(root) or ShelfManifest.read(root / MANIFEST_NAME) != shelf.manifest:
        raise _recovery()
    for path in (root / SEAL_NAME, (root / SEAL_PENDING).with_suffix(".partial")):
        cleanup._check_path(path)
    if (root / SEAL_NAME).exists():
        raise _recovery()
    request = _request(
        shelf.manifest, shelf._namespace_id, shelf._cas, shelf.revision, str(uuid.uuid4())
    )
    try:
        save_checkpoint(
            root / SEAL_PENDING,
            {
                "namespace": request.namespace_id,
                "revision": request.expected_revision,
                "operation": request.operation_id,
                "snapshot": request.args["snapshot_id"],
            },
            stage="index",
        )
        try:
            result = execute_namespace(shelf._handle, request, {})
        except NamespaceError as error:
            if error.effect == "none":
                outcome = namespace_operation(shelf._handle, request.operation_id)
                _require_abort(shelf, request, outcome.state)
                _clear(root)
            raise
        record = _publish(shelf, request, result)
        _clear(root)
        shelf._reopen_readonly()
        return record
    except BaseException:
        # No activity may escape on the old handle behind a committed snapshot.
        if _seal_pending(root) or shelf.sealed:
            shelf.close()
        raise


def recover_seal(root: Path) -> None:
    """Resolve a pending mode change under local ownership. Never take a snapshot here."""
    with cleanup.writer(root):
        if not _seal_pending(root):
            return
        marker = root / SEAL_PENDING
        cleanup._check_path(marker)
        manifest = ShelfManifest.read(root / MANIFEST_NAME)
        session = _session(root, create=False)
        try:
            doc = json.loads(marker.read_text())
            if isinstance(doc, dict) and "unseal" in doc:
                with _open_existing(open_namespace, root, session) as handle:
                    _finish_unseal(Shelf(root, manifest, handle), doc)
                return
            if (
                set(doc) != {"namespace", "revision", "operation", "snapshot"}
                or type(doc["revision"]) is not int
                or doc["revision"] < 0
                or str(uuid.UUID(doc["snapshot"], version=4)) != doc["snapshot"]
            ):
                raise _recovery()
            request = _request(
                manifest,
                doc["namespace"],
                read_store_identity(session.cas_root),
                doc["revision"],
                doc["snapshot"],
            )
        except (OSError, TypeError, AttributeError, KeyError, ValueError) as error:
            raise _recovery() from error
        if request.operation_id != doc["operation"]:
            raise _recovery()
        try:
            handle = _open_existing(open_namespace, root, session)
        except NamespaceError as error:
            if error.code != "namespace-storage-recovery-required":
                raise
            # Ordinary admission refuses prepared operations and unsettled receipts.
            recovered = recover_namespace(session.namespace_root, session.cas_root, session, None)
            if set(recovered.completed_operation_ids) - {request.operation_id}:
                raise _recovery() from error
            handle = _open_existing(open_namespace, root, session)
        with handle:
            shelf = Shelf(root, manifest, handle)
            if (
                shelf._namespace_id != request.namespace_id
                or shelf._cas != request.expected_cas
                or ShelfManifest.read(root / MANIFEST_NAME) != manifest
            ):
                raise _recovery()
            outcome = namespace_operation(handle, request.operation_id)
            if outcome.state == "committed" and outcome.result is not None:
                cleanup.resume(shelf)
                if (
                    shelf._read("inspect-snapshot", request.args).snapshot
                    != outcome.result.snapshot
                ):
                    raise _recovery()
                require_identity(shelf)
                _require_current(shelf)
                _publish(shelf, request, outcome.result)
                if not verify_seal(shelf).ok:
                    raise _recovery()
            else:
                _require_abort(shelf, request, outcome.state)
            _clear(root)


def _publish(shelf: Shelf, request: MutationRequest, result: MutationResult) -> SealRecord:
    snapshot = result.snapshot
    if (
        result.kind != "snapshot"
        or result.request_fingerprint != cleanup._fingerprint(request)
        or snapshot is None
        or snapshot.snapshot_id != request.args["snapshot_id"]
        or snapshot.captured_revision != request.expected_revision
        or result.revision_after != shelf.revision
        or result.revision_after != request.expected_revision + 1
    ):
        raise _recovery()
    manifest = (
        shelf.manifest
        if shelf.sealed
        else replace(shelf.manifest, mode="sealed", generation=shelf.manifest.generation + 1)
    )
    path = shelf.root / SEAL_NAME
    cleanup._check_path(path)
    existing = SealRecord.read(path) if path.exists() else None
    if existing is None:
        if shelf.sealed:
            raise _recovery()
        write_watermark(shelf, result.revision_after)
        for db in _stores(shelf.root):
            _set_journal(db, "delete")

    schema = _MANAGED_SEAL if manifest.schema == cleanup.MANAGED_SCHEMA else SEAL_SCHEMA
    if shelf._table_store:
        schema = _TABLE_SEAL
    digests = {
        name: hashlib.sha256(manifest.dumps().encode()).hexdigest()
        if name == MANIFEST_NAME
        else _digest(shelf.root / name)
        for name in _DIGESTS[schema]
    }
    record = SealRecord(
        manifest.generation,
        existing.sealed_at if existing else _now(),
        snapshot,
        result.revision_after,
        digests,
        schema,
    )
    if existing is None:
        _publish_text(
            path,
            json.dumps(record.to_mapping(), indent=2, sort_keys=True) + "\n",
            request.operation_id,
        )
    elif existing != record:
        # Never replace the original proof with digests of changed bytes.
        raise _recovery()
    if not shelf.sealed:
        _publish_text(shelf.root / MANIFEST_NAME, manifest.dumps(), request.operation_id)
        shelf.manifest = manifest
    else:
        sync_directory(shelf.root)
    return record


def _digest_problems(root: Path, record: SealRecord) -> list[str]:
    problems = []
    for name, expected in record.digests.items():
        path = root / name
        if not path.is_file():
            problems.append(f"sealed file missing: {name}")
        elif _digest(path) != expected:
            problems.append(f"digest differs from the seal record: {name}")
    return problems


def verify_seal(shelf: Shelf) -> VerifyReport:
    """Prove a directory is the artifact that was sealed, wherever it was copied."""
    problems: list[str] = []
    if not shelf.sealed:
        return VerifyReport(ok=False, problems=("shelf is not sealed",))
    record_path = shelf.root / SEAL_NAME
    try:
        record = SealRecord.read(record_path)
    except BibliosError as error:
        return VerifyReport(ok=False, problems=(str(error),))
    if (shelf.manifest.schema == cleanup.MANAGED_SCHEMA) != (
        record.schema != SEAL_SCHEMA
    ) or shelf._table_store != (record.schema == _TABLE_SEAL):
        problems.append("seal does not match the shelf's cleanup contract")
    problems.extend(_digest_problems(shelf.root, record))
    revision = shelf.revision
    if revision != record.sealed_revision:
        problems.append(
            f"namespace revision {revision} differs from the sealed revision "
            f"{record.sealed_revision}"
        )
    if record.sealed_revision != record.snapshot.captured_revision + 1:
        problems.append("sealed revision is not one above the snapshot's captured revision")
    try:
        view = shelf._read("inspect-snapshot", {"snapshot_id": record.snapshot.snapshot_id})
    except NamespaceError as error:
        problems.append(f"snapshot absent from the namespace: {error.code}")
    else:
        if view.snapshot != record.snapshot:
            problems.append("namespace snapshot differs from the seal record")
    db = shelf.chunks_db
    if db.is_file():
        try:
            with read_only_index(db) as conn:
                mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        except sqlite3.Error as error:
            problems.append(f"index database unreadable: {error}")
        else:
            if mode != "delete":
                problems.append(f"index journal is {mode!r}, not the rollback journal")
    if record.schema == _TABLE_SEAL:
        for name in (cleanup._LEDGER, "namespace/namespace.sqlite"):
            if _sidecars(shelf.root / name) or (shelf.root / (name + "-journal")).exists():
                problems.append(f"sealed sidecar present for {name}")
    for sidecar in _sidecars(db):
        problems.append(f"index sidecar present: {sidecar.name}")
    return VerifyReport(ok=not problems, problems=tuple(problems))


def _unseal_intent(shelf: Shelf, record: str | None) -> dict:
    # Reconstruct the same predecessor on either side of the manifest rename.
    # Keep the old digest so recovery can check the token even after unlink.
    token = Shelf._request_id(
        shelf.shelf_id,
        "unseal",
        manifest=asdict(replace(shelf.manifest, mode="sealed")),
        namespace=shelf._namespace_id,
        cas=asdict(shelf._cas),
        revision=shelf.revision,
        record=record,
    )
    return {"unseal": token, "record": record}


def _finish_unseal(shelf: Shelf, doc: dict) -> None:
    root = shelf.root
    proof = root / SEAL_NAME
    cleanup._check_path(proof)
    if (
        doc != _unseal_intent(shelf, doc["record"])
        or ShelfManifest.read(root / MANIFEST_NAME) != shelf.manifest
        or (proof.exists() and _digest(proof) != doc["record"])
        or (shelf.sealed and not proof.exists() and doc["record"] is not None)
    ):
        raise _recovery()
    if shelf.sealed:
        # Prove the old bytes before declaring a pre-commit interruption.
        if proof.exists() and _digest_problems(root, SealRecord.read(proof)):
            raise _recovery()
        _staged_path(root / MANIFEST_NAME, doc["unseal"]).unlink(missing_ok=True)
    else:
        # The publisher may have died between rename and directory sync.
        sync_directory(root)
        for db in _stores(root):
            _set_journal(db, "wal")
        proof.unlink(missing_ok=True)
        sync_directory(root)
    _clear(root)


def unseal(root: Path) -> Shelf:
    """Return a sealed (or incompletely sealed) shelf to dynamic and open it read-write."""
    root = Path(root).resolve()
    if _seal_pending(root):
        raise _recovery()
    manifest = ShelfManifest.read(root / MANIFEST_NAME)
    if manifest.mode != "sealed":
        raise BibliosError(f"shelf at {root} is not sealed")
    handle = _open_existing(open_namespace, root, _session(root, create=False))
    try:
        with cleanup.writer(root):
            if _seal_pending(root):
                raise _recovery()
            if ShelfManifest.read(root / MANIFEST_NAME) != manifest:
                raise BibliosError("shelf changed before unseal")
            shelf = Shelf(root, manifest, handle)
            proof = root / SEAL_NAME
            cleanup._check_path(proof)
            cleanup._check_path((root / SEAL_PENDING).with_suffix(".partial"))
            doc = _unseal_intent(shelf, _digest(proof) if proof.exists() else None)
            save_checkpoint(root / SEAL_PENDING, doc, stage="index")
            dynamic = replace(manifest, mode="dynamic")
            _publish_text(root / MANIFEST_NAME, dynamic.dumps(), doc["unseal"])
            shelf.manifest = dynamic
            _finish_unseal(shelf, doc)
        cleanup.resume(shelf)
        return shelf
    except BaseException:
        handle.close()
        raise


def _stores(root: Path) -> list[Path]:
    """The sealed SQLite stores: Palace's index and the accepted derived state."""
    stores = (root / "palace" / "index" / "chunks.sqlite", root / "palace" / "biblios.sqlite")
    return [db for db in stores if db.is_file()]


def _set_journal(db: Path, mode: str) -> None:
    """Switch the Palace database between WAL and the rollback journal.

    Into ``delete``: a truncating checkpoint must find no other connection busy, and the
    switch must leave no ``-wal`` or ``-shm`` file. Into ``wal``: the mode Palace's writers
    expect.
    """
    connection = sqlite3.connect(db, timeout=5.0, isolation_level=None)
    try:
        durable_writes(connection)
        if mode == "delete":
            busy, _, _ = connection.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
            if busy:
                raise BibliosError("the index is in use; a seal needs it idle")
        (result,) = connection.execute(f"PRAGMA journal_mode={mode.upper()}").fetchone()
    finally:
        connection.close()
    if result != mode:
        raise BibliosError(f"could not switch the index journal to {mode}: {result!r}")
    if mode == "delete" and (left := _sidecars(db)):
        raise BibliosError(f"index sidecars remain after the switch: {[p.name for p in left]}")


def _sidecars(db: Path) -> list[Path]:
    return [
        p for p in (db.with_name(db.name + "-wal"), db.with_name(db.name + "-shm")) if p.exists()
    ]


def _digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()
