"""A fresh owner must resolve interrupted requests before admitting another writer."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

import pytest
from castle import namespace_transactions
from castle.namespace import NamespaceError, NamespaceHandle, namespace_operation
from castle.namespace_environment import LocalSession

from biblios import (
    BibliosError,
    Column,
    ConsumerError,
    SealedShelfError,
    SealRecord,
    cleanup,
    cli,
    open_bound_shelf,
    open_shelf,
    unseal,
)
from biblios.shelf import SEAL_PENDING
from biblios.testing import HashEmbedder
from tests.support import NOTES, TIDE, make_shelf


def _tags(root):
    return [
        "set-tags",
        "--shelf",
        str(root),
        "note.txt",
        "--tag",
        "original",
        "--operation-id",
        "request",
        "--json",
    ]


def _interrupt(root, kind, stop):
    execute, publish = NamespaceHandle.execute, os.replace

    def dispatch(handle, request, *args):
        assert request.kind == kind
        print(request.operation_id, flush=True)
        if stop == "before":
            os._exit(77)
        result = execute(handle, request, *args)
        if stop == "committed":
            os._exit(77)
        return result

    def replace(source, destination):
        if Path(destination).name == stop:
            os._exit(77)
        publish(source, destination)
        if stop == "published" and Path(destination).name == "shelf.json":
            os._exit(77)

    NamespaceHandle.execute = dispatch
    if stop == "staging":
        namespace_transactions.content_io.write_stage = lambda *args: os._exit(77)
    elif stop in ("prepared", "rejected"):
        if stop == "rejected":

            def reject(*args, **kwargs):
                raise NamespaceError("namespace-name-conflict")

            namespace_transactions._changes = reject
        namespace_transactions.finish = lambda *args: os._exit(77)
    elif stop == "receipt":
        original = NamespaceHandle._receipt_state

        def receipt(handle, identity, state):
            if state == "durable":
                os._exit(77)
            original(handle, identity, state)

        NamespaceHandle._receipt_state = receipt
    os.replace = replace
    if kind == "unseal":
        import importlib

        module = importlib.import_module("biblios.seal")
        change, remove = module._set_journal, Path.unlink

        def journal(db, mode):
            change(db, mode)
            if stop == "journal":
                os._exit(77)

        def unlink(path, *args, **kwargs):
            remove(path, *args, **kwargs)
            if stop == "removed" and path.name == "seal.json":
                os._exit(77)

        module._set_journal, Path.unlink = journal, unlink
        with unseal(Path(root)):
            if stop == "reply":
                os._exit(77)
        return
    if kind == "set-metadata":
        cli.main(_tags(root))
    else:
        with open_shelf(root) as shelf:
            if kind == "create-file":
                shelf.add("note.txt", TIDE.encode())
            elif kind == "replace-content":
                shelf.update("note.txt", TIDE.encode(), operation_id="update")
            elif kind == "create-table":
                shelf.create_table("table", **_TABLE_OPTIONS)
            elif kind == "duplicate":
                shelf.copy("source", "copy", operation_id="copy")
            else:
                shelf.seal()
            if stop == "reply":
                os._exit(77)


def _lost(root, kind, stop):
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "from tests.test_lifecycle import _interrupt; import sys; _interrupt(*sys.argv[1:])",
            str(root),
            kind,
            stop,
        ],
        env=dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1])),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 77, (kind, stop, result.stderr)
    return result.stdout.strip()


def test_tag_retry_follows_original_even_after_path_reuse(tmp_path, capsys):
    shelf, _ = make_shelf(tmp_path)
    with shelf:
        first = shelf.add("note.txt", b"original", dates={"created": "then"})
        revision = shelf.revision
    operation = _lost(shelf.root, "set-metadata", "committed")
    with open_shelf(shelf.root) as owner:
        assert owner.tags("note.txt") == ("original",) and owner.revision == revision + 1
        assert owner.stat("note.txt").metadata.dates == {"created": "then"}
        assert namespace_operation(owner._handle, operation).state == "committed"
        owner.rename("note.txt", "moved.txt")
        owner.set_tags("moved.txt", ["later"])
        owner.add("note.txt", b"replacement")
        revision = owner.revision
    assert cli.main(_tags(shelf.root)) == 0
    entry = json.loads(capsys.readouterr().out)
    assert entry["entry_id"] == first.entry_id and entry["metadata"]["tags"] == ["later"], (
        "tag retry selected a replacement or rewrote later metadata"
    )
    with open_shelf(shelf.root) as owner:
        assert owner.revision == revision and owner.tags("note.txt") == ()
        owner.remove("moved.txt")
        revision = owner.revision
    assert cli.main(_tags(shelf.root)) == 1
    assert "retired" in capsys.readouterr().err
    with open_shelf(shelf.root) as owner:
        assert owner.revision == revision and owner.tags("note.txt") == ()


def test_unsubmitted_tag_retry_requires_the_same_target(tmp_path):
    for race in ("same", "replaced", "edited"):
        shelf, _ = make_shelf(tmp_path / race)
        with shelf:
            first = shelf.add("note.txt", b"old")
            revision = shelf.revision
        operation = _lost(shelf.root, "set-metadata", "before")
        with open_shelf(shelf.root) as owner:
            assert owner.revision == revision and owner.tags("note.txt") == ()
            assert namespace_operation(owner._handle, operation).state == "unknown"
            if race == "replaced":
                owner.remove("note.txt")
                owner.add("note.txt", b"independent")
            elif race == "edited":
                owner.set_tags("note.txt", ["later"])
            revision = owner.revision
            expected = owner.stat("note.txt")
        with open_shelf(shelf.root) as owner:
            if race != "same":
                try:
                    owner.set_tags("note.txt", ["original"], operation_id="request")
                except ConsumerError as error:
                    assert error.code == "operation-conflict"
                else:
                    raise AssertionError("unsubmitted retry overwrote competing work")
                assert owner.revision == revision and owner.stat("note.txt") == expected
                assert namespace_operation(owner._handle, operation).state == "unknown"
            else:
                entry = owner.set_tags("note.txt", ["original"], operation_id="request")
                assert entry.entry_id == first.entry_id and owner.revision == revision + 1
                assert namespace_operation(owner._handle, operation).state == "committed"


def test_unsubmitted_paths_cannot_follow_a_replaced_directory(tmp_path, monkeypatch):
    """The competing removal scrubs the old entry IDs before the requests return."""
    key = "cd711c6e-857b-4d6c-9377-f39c81a5084a"
    calls = (
        lambda s: s.add("folder/new.txt", b"new", operation_id=key),
        lambda s: s.mkdir("folder/child", operation_id=key),
        lambda s: s.create_table("folder/t", columns=(Column("body"),), operation_id=key),
        lambda s: s.update("folder/note.txt", b"unsubmitted", operation_id=key),
        lambda s: s.rename("folder/note.txt", "new.txt", operation_id=key),
        lambda s: s.move("stable.txt", "folder/moved.txt", operation_id=key),
        lambda s: s.copy("folder", "copy", operation_id=key),
    )
    requests = []

    def stop(handle, request, *args):
        requests.append(request)
        raise OSError("before dispatch")

    shelf, _ = make_shelf(tmp_path)
    with shelf:
        shelf.mkdir("folder")
        shelf.add("folder/note.txt", b"first")
        stable = shelf.add("stable.txt", b"stay")
        revision = shelf.revision
        with monkeypatch.context() as fault:
            fault.setattr(NamespaceHandle, "execute", stop)
            for call in calls:
                with pytest.raises(OSError, match="before dispatch"):
                    call(shelf)
    with open_shelf(shelf.root) as owner:
        assert owner.revision == revision and len(requests) == len(calls)
        owner.remove("folder")
        owner.mkdir("folder")
        other = owner.add("folder/note.txt", b"independent")
        revision = owner.revision
    with open_shelf(shelf.root) as owner:
        for request, call in zip(requests, calls, strict=True):
            try:
                call(owner)
            except ConsumerError as error:
                assert error.code == "operation-conflict" and error.effect == "none"
            else:
                raise AssertionError(f"unsubmitted request selected a replacement: {request.kind}")
            assert namespace_operation(owner._handle, request.operation_id).state == "unknown"
        assert owner.revision == revision and owner.download(other.entry_id) == b"independent"
        assert owner.stat("stable.txt").entry_id == stable.entry_id
        assert [entry.entry_id for entry in owner.ls("folder")] == [other.entry_id]


def test_unchanged_retry_reuses_the_saved_creation_inputs(tmp_path, monkeypatch):
    from biblios import shelf as directory

    original = NamespaceHandle.execute
    requests = []

    def stop(handle, request, *args):
        requests.append(request)
        raise OSError("before dispatch")

    def capture(handle, request, *args):
        assert request == requests[-1], "retry regenerated the request"
        return original(handle, request, *args)

    shelf, _ = make_shelf(tmp_path)
    with shelf:
        shelf.mkdir("folder")
        shelf.add("folder/note.txt", b"first")
    for call in (
        lambda s: s.add("new.txt", b"added", operation_id="add"),
        lambda s: s.mkdir("child", operation_id="mkdir"),
        lambda s: s.copy("folder", "copy", operation_id="copy"),
    ):
        with open_shelf(shelf.root) as owner, monkeypatch.context() as fault:
            revision = owner.revision
            fault.setattr(directory, "_now", lambda: "2020-01-01T00:00:00Z")
            fault.setattr(NamespaceHandle, "execute", stop)
            with pytest.raises(OSError, match="before dispatch"):
                call(owner)
        with open_shelf(shelf.root) as owner, monkeypatch.context() as fault:
            fault.setattr(NamespaceHandle, "execute", capture)
            result = call(owner)
            assert result.operation_id == requests[-1].operation_id and not result.replayed
            assert owner.revision == revision + 1
        with open_shelf(shelf.root) as owner:
            again = call(owner)
            assert again.replayed and again.entry_id == result.entry_id
            assert owner.revision == revision + 1


def test_add_refuses_unreadable_metadata_before_creating_an_entry(tmp_path):
    shelf, _ = make_shelf(tmp_path)
    with shelf:
        revision = shelf.revision
        try:
            shelf.add("bad.txt", b"data", tags=[42], operation_id="add")
        except BibliosError as error:
            assert "tags must be a list of strings" in str(error)
        assert shelf.revision == revision, "file creation committed unreadable metadata"
    with open_shelf(shelf.root) as owner:
        assert owner.ls() == []
        entry = owner.add("bad.txt", b"data", tags=["valid"], operation_id="add")
        assert owner.tags("bad.txt") == ("valid",) and entry.revision_after == revision + 1


_TABLE_OPTIONS = dict(
    columns=(Column("alpha"), Column("beta")),
    searchable=("beta", "alpha"),
    operation_id="10c5bf13-d39a-4dce-9917-52fefb3b98b0",
)


def test_lost_reservation_reply_fences_the_handle_until_reopen(tmp_path, monkeypatch):
    real = cleanup.ledger

    @contextmanager
    def lose_reply(root, **options):
        with real(root, **options) as db:
            yield db
            recorded = options.get("write") and db.execute(query).fetchone()
        if recorded:
            raise OSError("lost reservation reply")

    for kind in ("delete", "replace", "table", "row"):
        shelf, _ = make_shelf(tmp_path / kind)
        with shelf:
            item = shelf.add("note.txt", NOTES.encode())
            query = "SELECT 1 FROM owner WHERE intent IS NOT NULL"
            if kind == "row":
                table = shelf.create_table("table", **_TABLE_OPTIONS)
                values = {"alpha": "keep", "beta": "also"}
                row = table.insert(values)
                query = "SELECT 1 FROM row_erase"
            revision = shelf.revision
            with monkeypatch.context() as fault:
                fault.setattr(cleanup, "ledger", lose_reply)
                with pytest.raises(ConsumerError, match="cleanup-recovery-required"):
                    if kind == "delete":
                        shelf.remove("note.txt", operation_id="remove")
                    elif kind == "replace":
                        shelf.update("note.txt", TIDE.encode(), operation_id="update")
                    elif kind == "table":
                        shelf.create_table("table", **_TABLE_OPTIONS)
                    else:
                        table.delete(row.row_id, if_version=1)
            try:
                shelf.mkdir("unrelated")
            except BibliosError as error:
                assert "closed" in str(error)
            else:
                raise AssertionError("an unresolved reservation admitted a second writer")
        with open_shelf(shelf.root) as owner:
            assert owner.revision == revision and owner.download(item.entry_id) == NOTES.encode()
            assert not owner.cleanup_status().pending
            if kind == "row":
                assert owner.table("table").get(row.row_id).values == values


def test_first_use_rejection_keeps_the_original_shelf(tmp_path, monkeypatch):
    def reject(*args, **kwargs):
        raise NamespaceError("namespace-revision-conflict")

    for managed in (False, True):
        shelf, _ = make_shelf(tmp_path / str(managed))
        with shelf:
            item = shelf.add("note.txt", NOTES.encode())
            if managed:
                shelf.update("note.txt", TIDE.encode())
                shelf.drain_cleanup()
            revision = shelf.revision
            original = shelf.download(item.entry_id)
            manifest = (shelf.root / "shelf.json").read_bytes()
            with pytest.raises(ConsumerError, match="namespace-name-conflict") as collision:
                shelf.create_table("note.txt", **_TABLE_OPTIONS)
            assert collision.value.effect == "none"
            with monkeypatch.context() as fault:
                fault.setattr(namespace_transactions, "_changes", reject)
                with pytest.raises(NamespaceError, match="namespace-revision-conflict") as conflict:
                    shelf.update("note.txt", b"refused", operation_id="update")
            assert conflict.value.effect == "none"
        with open_shelf(shelf.root) as owner:
            assert owner.revision == revision and owner.download(item.entry_id) == original
            for key in (_TABLE_OPTIONS["operation_id"], conflict.value.operation_id):
                assert namespace_operation(owner._handle, key).state == "rejected"
            assert (shelf.root / "shelf.json").read_bytes() == manifest, (
                "a refused first use published a new shelf format"
            )
            assert (shelf.root / "cleanup.sqlite").exists() == managed
            assert not owner._table_store and not owner.cleanup_status().pending, (
                "a rejected request left bookkeeping behind"
            )
            with pytest.raises(NamespaceError, match="namespace-revision-conflict"):
                owner.update("note.txt", b"refused", operation_id="update")
            assert owner.revision == revision


def test_first_use_recovery_follows_only_the_original_outcome(tmp_path):
    for kind, stop in (
        ("replace-content", "before"),
        ("replace-content", "staging"),
        ("replace-content", "prepared"),
        ("create-table", "rejected"),
        ("create-table", "committed"),
        ("create-table", "published"),
    ):
        shelf, _ = make_shelf(tmp_path / stop)
        with shelf:
            item = shelf.add("note.txt", NOTES.encode())
            revision = shelf.revision
            manifest = (shelf.root / "shelf.json").read_bytes()
        token = _lost(shelf.root, kind, stop)
        with open_shelf(shelf.root) as owner:
            status = namespace_operation(owner._handle, token)
            if stop in ("before", "staging", "rejected"):
                assert status.state == ("unknown" if stop == "before" else "rejected")
                assert owner.revision == revision and not owner.cleanup_status().pending
                assert owner.download(item.entry_id) == NOTES.encode()
                assert (owner.root / "shelf.json").read_bytes() == manifest
                assert not (owner.root / "cleanup.sqlite").exists()
                if stop == "before":
                    actual = owner.update("note.txt", TIDE.encode(), operation_id="update")
                    assert not actual.replayed and actual.operation_id == token
                continue
            assert status.state == "committed" and owner.revision == revision + 1
            if kind == "replace-content":
                assert owner.download(item.entry_id) == TIDE.encode()
                assert owner.update("note.txt", TIDE.encode(), operation_id="update").replayed
                assert owner.cleanup_status().pending == 1
                owner.drain_cleanup()
                assert owner.cleanup_status().pending == 0
            else:
                table = owner.create_table("table", **_TABLE_OPTIONS)
                assert owner._table_store, "a committed table lacks its row store"
                assert table.searchable == ("alpha", "beta") and owner.revision == revision + 1
                row = table.insert({"alpha": "left", "beta": "right"})
                assert table.get(row.row_id).values == {"alpha": "left", "beta": "right"}


def test_pending_replacement_binds_the_old_version_before_recovery(tmp_path):
    shelf, _ = make_shelf(tmp_path)
    with shelf:
        note = shelf.add("note.txt", NOTES.encode())
        old = shelf.stat("note.txt").cas_id
        other = shelf.add("other.txt", b"independent")
        unrelated = shelf.stat("other.txt").cas_id
        manifest = (shelf.root / "shelf.json").read_bytes()
    operation = _lost(shelf.root, "replace-content", "committed")
    with cleanup.ledger(shelf.root, write=True) as db:
        db.execute("UPDATE edits SET content=? WHERE operation=?", (unrelated, operation))
    try:
        with open_shelf(shelf.root):
            raise AssertionError("a different version became eligible for erasure")
    except ConsumerError as error:
        assert error.code == "cleanup-recovery-required"
    assert (shelf.root / "shelf.json").read_bytes() == manifest
    with cleanup.ledger(shelf.root, write=True) as db:
        db.execute("UPDATE edits SET content=? WHERE operation=?", (old, operation))
    with open_shelf(shelf.root) as owner:
        assert namespace_operation(owner._handle, operation).state == "committed"
        assert owner.drain_cleanup().pending == 0
        assert owner.download(note.entry_id) == TIDE.encode()
        assert owner.download(other.entry_id) == b"independent"


def test_file_commit_survives_failed_index_bookkeeping(tmp_path, monkeypatch, capsys):
    import sqlite3

    from biblios.derived import VolatileStore

    shelf, settings = make_shelf(tmp_path)
    with shelf:
        revision = shelf.revision
        manifest = (shelf.root / "shelf.json").read_bytes()
    original = tmp_path / "first.txt"
    original.write_bytes(TIDE.encode())
    command = [
        "add",
        "--shelf",
        str(shelf.root),
        original.name,
        str(original),
        "--media-type",
        "text/plain",
        "--operation-id",
        "create-once",
        "--json",
    ]

    def unavailable(*args):
        raise sqlite3.OperationalError("failed storage step")

    for method, committed in (("record_intents", False), ("grant", True), ("stored_request", True)):
        with monkeypatch.context() as fault:
            fault.setattr(VolatileStore, method, unavailable)
            assert cli.main(command) == 1
        reply = capsys.readouterr()
        assert not reply.out and "failed storage step" not in reply.err
        with open_shelf(shelf.root) as owner:
            assert owner.revision == revision + committed
            if not committed:
                assert "durability-unavailable (none)" in reply.err
                assert not owner.ls() and (owner.root / "shelf.json").read_bytes() == manifest
                continue
            assert "completion-unavailable (namespace-committed)" in reply.err, (
                "lost the confirmed source commit"
            )
            entry = owner.stat(original.name)
            assert owner.download(entry.entry_id) == TIDE.encode()
    assert cli.main(command) == 0 and json.loads(capsys.readouterr().out)["replayed"]
    with open_shelf(shelf.root) as owner:
        assert owner.revision == revision + 1
        assert owner.reconcile(settings, embedder=HashEmbedder()).accepted
        assert "Tide tables" in owner.read(entry.entry_id).text


def test_committed_ingestion_recovers_its_mirror_without_redispatch(tmp_path):
    for kind in ("create-file", "replace-content", "duplicate"):
        shelf, settings = make_shelf(tmp_path / kind)
        with shelf:
            if kind == "replace-content":
                shelf.add("note.txt", NOTES.encode())
            elif kind == "duplicate":
                shelf.mkdir("source")
                shelf.add("source/note.txt", TIDE.encode())
            shelf.reconcile(settings, embedder=HashEmbedder())
            before = shelf.revision
        operation = _lost(shelf.root, kind, "committed")
        with open_shelf(shelf.root) as owner:
            path = "copy/note.txt" if kind == "duplicate" else "note.txt"
            entry = owner.stat(path)
            outcome = namespace_operation(owner._handle, operation)
            assert outcome.state == "committed" and owner.revision == before + 1
            assert owner.download(entry.entry_id) == TIDE.encode()
            if kind == "replace-content":
                with pytest.raises(BibliosError, match="pending-conversion"):
                    owner.read(entry.entry_id)
            elif kind == "duplicate":
                owner.remove("source")
                assert namespace_operation(owner._handle, operation).state == "retired"
                assert owner.download(entry.entry_id) == TIDE.encode()
            revision = owner.revision
            embedder = HashEmbedder()
            result = owner.reconcile(settings, embedder=embedder)
            assert result.outcome(entry.entry_id).outcome == "searchable", (
                "committed source stranded without a creation grant"
            )
            assert "Tide tables" in owner.read(entry.entry_id).text
            assert owner.revision == revision and len(embedder.calls) <= 1
            mirror = owner.mirror_path(entry.entry_id)
            mirror.write_bytes(mirror.read_bytes() + b"\nuser edit\n")
        with open_shelf(shelf.root) as owner:
            if kind == "duplicate":
                assert owner.copy("source", "copy", operation_id="copy").redacted
            elif kind == "replace-content":
                assert owner.update(path, TIDE.encode(), operation_id="update").replayed
            owner.reconcile(settings, embedder=embedder, entry_ids=[entry.entry_id])
            assert owner.revision == revision and b"user edit" in mirror.read_bytes()


def test_matching_intent_and_entry_alone_cannot_authorize_conversion(tmp_path, monkeypatch):
    """Only the recorded request may consume an interrupted writer's intent."""
    original = NamespaceHandle.execute

    def other_write(handle, request, *args):
        other = replace(request, args={**request.args, "name": "other.txt"})
        original(handle, other, *args)
        raise OSError("lost reply")

    shelf, settings = make_shelf(tmp_path)
    with shelf, monkeypatch.context() as fault:
        fault.setattr(NamespaceHandle, "execute", other_write)
        with pytest.raises(OSError, match="lost reply"):
            shelf.add("requested.txt", NOTES.encode(), operation_id="add")
    with open_shelf(shelf.root) as owner:
        entry = owner.stat("other.txt")
        embedder = HashEmbedder()
        result = owner.reconcile(settings, embedder=embedder)
        refused = result.outcome(entry.entry_id)
        assert (refused.outcome, refused.code) == ("unrecorded", "creation-grant-required"), (
            "a different request inherited creation authority"
        )
        assert not embedder.calls and not owner.mirror_path(entry.entry_id).exists()


def test_rejected_tags_do_not_retarget_after_competing_rename(tmp_path, monkeypatch):
    shelf, _ = make_shelf(tmp_path)
    with shelf:
        shelf.add("note.txt", b"original")
        revision = shelf.revision
        with pytest.raises(BibliosError, match="tags must be a list of strings"):
            shelf.set_tags("note.txt", [42], operation_id="malformed")
        assert shelf.revision == revision and shelf.tags("note.txt") == (), (
            "invalid metadata committed before validation"
        )

        def reject(*args, **kwargs):
            raise NamespaceError("namespace-name-conflict")

        with monkeypatch.context() as fault:
            fault.setattr(namespace_transactions, "_changes", reject)
            with pytest.raises(NamespaceError, match="namespace-name-conflict") as refusal:
                shelf.set_tags("note.txt", ["test"], operation_id="fixed")
        operation = refusal.value.operation_id
        assert namespace_operation(shelf._handle, operation).state == "rejected"
        assert shelf.revision == revision and shelf.tags("note.txt") == ()
    with open_shelf(shelf.root) as writer:
        writer.rename("note.txt", "moved.txt")
        writer.add("note.txt", b"new")
        revision = writer.revision
    with open_shelf(shelf.root) as owner:
        with pytest.raises(NamespaceError, match="namespace-name-conflict"):
            owner.set_tags("note.txt", ["test"], operation_id="fixed")
        assert owner.revision == revision and owner.tags("note.txt") == ()


def test_a_fresh_owner_resolves_the_one_seal_snapshot(tmp_path):
    for stop in (
        "before",
        "rejected",
        "staging",
        "prepared",
        "receipt",
        "committed",
        "watermark.json",
        "seal.json",
        "shelf.json",
        "published",
        "reply",
    ):
        shelf, settings = make_shelf(tmp_path / stop)
        with shelf:
            shelf.add("note.txt", NOTES.encode())
            shelf.reconcile(settings, embedder=HashEmbedder())
            revision = shelf.revision
            original = (shelf.root / "shelf.json").read_bytes()
        operation = _lost(shelf.root, "snapshot", stop)
        if stop == "published":
            with pytest.raises(ConsumerError, match="seal-recovery-required"):
                unseal(shelf.root)
        with open_shelf(shelf.root) as owner:
            outcome = namespace_operation(owner._handle, operation)
            if stop in ("before", "rejected"):
                assert outcome.state == ("unknown" if stop == "before" else "rejected")
                assert owner.revision == revision
                assert not owner.sealed and (shelf.root / "shelf.json").read_bytes() == original
                assert owner.seal().generation == 1 and owner.revision == revision + 1
                continue
            assert owner.sealed, f"fresh writer admitted over committed snapshot at {stop}"
            assert owner.verify_seal().ok and outcome.state == "committed"
            record = SealRecord.read(owner.root / "seal.json")
            assert record.snapshot == outcome.result.snapshot
            assert record.generation == owner.manifest.generation == 1
            with pytest.raises(SealedShelfError):
                owner.add("competing.txt", b"late")
            with pytest.raises(BibliosError, match="already sealed"):
                owner.seal()
            assert owner.revision == record.sealed_revision == revision + 1
            assert not list(owner.root.glob("*.tmp"))


def test_pending_seal_fences_bindings_and_refuses_changed_evidence(tmp_path):
    shelf, settings = make_shelf(tmp_path)
    with shelf:
        shelf.add("note.txt", NOTES.encode())
        shelf.reconcile(settings, embedder=HashEmbedder())
        binding = replace(shelf.local_binding(), ownership="owned")
        revision = shelf.revision
    root = shelf.root
    _lost(root, "snapshot", "shelf.json")
    session = LocalSession(binding.namespace_root, binding.castle_root, root / "namespace.lock")
    with pytest.raises(ConsumerError, match="seal-recovery-required"):
        open_bound_shelf(binding, session)
    pending = root / SEAL_PENDING
    digest_record = (root / "seal.json").read_bytes()
    manifest = (root / "shelf.json").read_bytes()
    original = pending.read_bytes()
    pending.write_text(json.dumps({**json.loads(original), "revision": revision + 1}))
    with pytest.raises(ConsumerError, match="seal-recovery-required"):
        open_shelf(root)
    pending.write_bytes(original)
    # Even valid JSON with changed bytes must not get a new digest after publication.
    watermark = root / "palace" / "watermark.json"
    previous = watermark.read_bytes()
    watermark.write_bytes(previous + b" ")
    with pytest.raises(ConsumerError, match="seal-recovery-required"):
        open_shelf(root)
    assert (root / "shelf.json").read_bytes() == manifest, "published a changed seal"
    assert (root / "seal.json").read_bytes() == digest_record and pending.read_bytes() == original
    watermark.write_bytes(previous)
    with open_shelf(root) as owner:
        assert owner.verify_seal().ok and owner.revision == revision + 1


def test_interrupted_unseal_preserves_or_finishes_the_same_generation(tmp_path):
    for stop in ("shelf.json", "published", "journal", "removed", "reply"):
        shelf, settings = make_shelf(tmp_path / stop)
        with shelf:
            entry = shelf.add("note.txt", NOTES.encode())
            shelf.reconcile(settings, embedder=HashEmbedder())
            record = shelf.seal()
        proof = shelf.root / "seal.json"
        original = proof.read_bytes()
        _lost(shelf.root, "unseal", stop)
        with open_shelf(shelf.root) as owner:
            assert owner.revision == record.sealed_revision
            assert owner.manifest.generation == record.generation
            assert owner.download(entry.entry_id) == NOTES.encode()
            if stop == "shelf.json":
                assert owner.sealed and owner.verify_seal().ok, "unseal changed a sealed file"
                assert proof.read_bytes() == original
            else:
                assert not owner.sealed and not proof.exists(), "unseal left the old record"
                for db in (owner.chunks_db, owner.palace_store / "biblios.sqlite"):
                    with db.open("rb") as stream:
                        stream.seek(18)
                        assert stream.read(2) == b"\x02\x02", "unfinished WAL transition"
                assert owner.seal().generation == record.generation + 1
                assert owner.revision == record.sealed_revision + 1 and owner.verify_seal().ok
            assert not (owner.root / SEAL_PENDING).exists() and not list(owner.root.glob("*.tmp"))


def test_pending_unseal_refuses_changed_record_and_competing_binding(tmp_path):
    for stop in ("published", "shelf.json", "journal"):
        shelf, settings = make_shelf(tmp_path / stop)
        with shelf:
            shelf.add("note.txt", NOTES.encode())
            shelf.reconcile(settings, embedder=HashEmbedder())
            binding = replace(shelf.local_binding(), ownership="owned")
            shelf.seal()
        root = shelf.root
        manifest = root / "shelf.json"
        sealed = manifest.read_bytes()
        _lost(root, "unseal", stop)
        session = LocalSession(binding.namespace_root, binding.castle_root, root / "namespace.lock")
        with pytest.raises(ConsumerError, match="seal-recovery-required"):
            open_bound_shelf(binding, session).close()
        proof = root / "seal.json"
        original = proof.read_bytes()
        proof.write_bytes(original + b" ")
        with pytest.raises(ConsumerError, match="seal-recovery-required"):
            open_shelf(root).close()
        assert proof.read_bytes() == original + b" " and (root / SEAL_PENDING).exists()
        proof.write_bytes(original)
        if stop == "journal":
            # A stale sealed manifest cannot undo a committed journal change.
            current = manifest.read_bytes()
            manifest.write_bytes(sealed)
            with pytest.raises(ConsumerError, match="seal-recovery-required"):
                open_shelf(root).close()
            assert (root / SEAL_PENDING).exists()
            manifest.write_bytes(current)
        with open_shelf(root) as owner:
            assert owner.sealed == (stop == "shelf.json")
            assert owner.verify_seal().ok if owner.sealed else not proof.exists()


def test_known_snapshot_rejection_preserves_the_dynamic_shelf(tmp_path, monkeypatch):
    shelf, settings = make_shelf(tmp_path)
    with shelf:
        shelf.add("note.txt", NOTES.encode())
        shelf.reconcile(settings, embedder=HashEmbedder())
        revision = shelf.revision
        original = (shelf.root / "shelf.json").read_bytes()

        def reject(*args):
            raise NamespaceError("namespace-revision-conflict", effect="none")

        with monkeypatch.context() as fault:
            fault.setattr(NamespaceHandle, "execute", reject)
            with pytest.raises(NamespaceError):
                shelf.seal()
        assert not (shelf.root / SEAL_PENDING).exists(), "rejection left a seal pending"
        assert not shelf.sealed and shelf.revision == revision
        assert (shelf.root / "shelf.json").read_bytes() == original
        shelf.add("another.txt", b"another")
    with open_shelf(shelf.root) as owner:
        assert not owner.sealed and owner.revision == revision + 1
