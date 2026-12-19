"""Synthetic table lifecycles on the public directory and bound clients."""

from __future__ import annotations

import shutil
import sqlite3
import threading
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import replace

from palace.index.pacing import WaitInterrupted, check_scope

from biblios import (
    Attachment,
    Column,
    ConsumerError,
    CurationRequest,
    Eq,
    Hit,
    ImportFolder,
    ImportItem,
    RowHit,
    RowWrite,
    cleanup,
    open_shelf,
    open_stack,
    row_index,
)
from biblios.testing import HashEmbedder, OverlapReranker
from tests.consumer_fixtures import ADDED, consumer_fixture, identifier, inventory
from tests.support import make_shelf, make_shelves


def _messages(shelf, name="messages"):
    return shelf.create_table(name, columns=(Column("body"),), searchable=("body",))


def _code(call):
    try:
        call()
    except ConsumerError as error:
        return error.code
    return "accepted"


def _contains(root, *markers):
    return sorted(
        str(file.relative_to(root))
        for file in root.rglob("*")
        if file.is_file() and any(m in file.read_bytes() for m in markers)
    )


def _file(shelf, name, data):
    entry = shelf.resolve(shelf.add(name, data).entry_id)
    return Attachment(entry.entry_id, entry.cas_id)


def test_failed_table_readback_keeps_the_confirmed_creation(tmp_path, monkeypatch):
    import pytest
    from castle import tables
    from castle.namespace import NamespaceError

    shelf, _ = make_shelf(tmp_path)
    options = dict(columns=(Column("body"),), operation_id=identifier())

    def unavailable(handle, table_id):
        raise NamespaceError("namespace-io-failed")

    with shelf:
        before = shelf.revision
    for _ in range(2):
        with open_shelf(shelf.root) as owner, monkeypatch.context() as fault:
            fault.setattr(tables, "get_table", unavailable)
            with pytest.raises(ConsumerError) as error:
                owner.create_table("notes", **options)
            assert (error.value.code, error.value.effect) == (
                "namespace-io-failed",
                "namespace-committed",
            ), "lost the confirmed table creation"

    with open_shelf(shelf.root) as fresh:
        original = fresh.table("notes")
        assert fresh.create_table("notes", **options).table_id == original.table_id
        assert fresh.revision == before + 1


def test_a_create_retry_follows_only_its_original_table(tmp_path):
    """A path is not an identity. A retry cannot switch tables or change its arguments."""
    shelf, _ = make_shelf(tmp_path)
    with shelf:
        shelf.mkdir("other")
        options = dict(columns=(Column("body"),), searchable=("body",), operation_id=identifier())
        first = shelf.create_table("notes", **options)
        added = first.insert({"body": "night watch"})
        shelf.copy("notes", "other/notes")
        first.update(added.row_id, {"body": "dawn patrol"}, if_version=1)
        shelf.rename("notes", "journal")
        fresh = _messages(shelf, "notes")
        retried = shelf.create_table("notes", **options)
        conflict = _code(lambda: shelf.create_table("other/notes", **options))
        frozen = shelf.table("other/notes").get(added.row_id)
        assert (
            retried.table_id,
            retried.get(added.row_id).values,
            frozen.values,
            fresh.select().rows,
            conflict,
        ) == (
            first.table_id,
            {"body": "dawn patrol"},
            {"body": "night watch"},
            (),
            "namespace-operation-conflict",
        ), "a retry switched identities or accepted a different request"


def test_competing_row_versions_have_a_single_winner(tmp_path):
    """A shelf revision cannot distinguish two edits to the same row version."""
    shelf, _ = make_shelf(tmp_path)
    with shelf:
        table = _messages(shelf)
        revision = shelf.revision
        first = table.insert({"body": "seed"})
        table.insert({"body": "seed"})
        predicate = Eq("body", "seed")
        cursor = table.select(where=predicate, limit=1).after
        barrier = threading.Barrier(2)

        def attempt(body):
            barrier.wait()
            return _code(lambda: table.update(first.row_id, {"body": body}, if_version=1))

        with ThreadPoolExecutor(2) as pool:
            results = sorted(pool.map(attempt, ["cobalt", "violet"]))
        expired = _code(lambda: table.select(where=predicate, after=cursor))
        assert (results, expired, table.get(first.row_id).version, shelf.revision) == (
            ["accepted", "namespace-row-conflict"],
            "namespace-cursor-expired",
            2,
            revision,
        ), "an old continuation or competing write survived the commit"


def test_import_dependency_stops_erasure_before_any_effect(tmp_path):
    """Previewing the file with its owning table can hide a surviving literal reference."""
    fixture = consumer_fixture(tmp_path)
    try:
        owner = fixture.reopen()
        a, b = identifier(), identifier()
        entries = tuple(
            ImportItem(key, fixture.root_id, name, data, "text/plain", ADDED)
            for key, name, data in ((a, "first.txt", b"goldcrest"), (b, "second.txt", b"starling"))
        )
        owner.curate(
            CurationRequest(
                identifier(), owner.view.revision, ImportFolder(fixture.root_id, entries)
            )
        )
        link = Attachment(a, owner.resolve(a).cas_id)
        table = _messages(owner)
        row = table.insert({"body": "nest"}, attachments=(link,))
        table.insert({"body": link.cas_id})
        outcome = _code(lambda: table.delete(row.row_id, if_version=1))
        assert (
            outcome == "namespace-dependency-conflict"
            and table.get(row.row_id).attachments == (link,)
            and owner.download(a) == b"goldcrest"
            and owner.download(b) == b"starling"
            and not owner.cleanup_status().pending
        ), "an unsafe attachment release changed the shelf"
    finally:
        fixture.close()


def test_erase_recovers_last_links_and_discards_the_projection(tmp_path, monkeypatch):
    """Interrupt immediately after source commit. Reopen must finish without asking a provider."""
    shelf, settings = make_shelf(tmp_path)
    with shelf:
        table = _messages(shelf)
        owner = _messages(shelf, "survivor")
        shared = _file(shelf, "both.txt", b"tropicbird independent")
        unique = _file(shelf, "private.bin", b"\x00\xffsecret_payload")
        keep = owner.insert({"body": "independent"}, attachments=(shared,))
        request = RowWrite(
            table.table_id,
            1,
            identifier(),
            "insert",
            values={"body": "kingfisherpayload"},
            attachments=(shared, unique),
        )
        row = shelf.write_row(request)
        shelf.reconcile(settings, embedder=HashEmbedder())
        op = identifier()

        def interrupt(*args):
            raise OSError("interrupted release")

        with monkeypatch.context() as fault:
            fault.setattr(cleanup, "_finish_erasure", interrupt)
            error = _code(lambda: table.delete(row.row_id, if_version=1, operation_id=op))
    with open_shelf(shelf.root) as recovered:
        retry = recovered.write_row(request)
        changed = _code(lambda: recovered.write_row(replace(request, values={"body": "changed"})))
        residue = _contains(
            shelf.root, b"secret_payload", b"kingfisherpayload", row.row_id.encode()
        )
        intact = recovered.download(shared.entry_id)
        recovered.remove("survivor")
        assert (
            error,
            retry.redacted,
            changed,
            residue,
            intact,
            recovered.row_operation(keep.operation_id).redacted,
            _contains(shelf.root, b"tropicbird independent", keep.row_id.encode()),
            recovered.cleanup_status().pending,
        ) == (
            "cleanup-recovery-required",
            True,
            "namespace-operation-conflict",
            [],
            b"tropicbird independent",
            True,
            [],
            0,
        ), "recovery left excised data or lost an independent owner"


def test_only_undiscovered_erasure_preserves_the_vector_feed(tmp_path, monkeypatch):
    """No attachment or job ever existed for the new row. A withdrawn hit is different."""
    from biblios import BoundShelf

    shelf, settings = make_shelf(tmp_path)
    with shelf:
        table = _messages(shelf)
        old = table.insert({"body": "bilberrypayload"})
        embedder = HashEmbedder()
        shelf.reconcile(settings, embedder=embedder)
        assert shelf.wait_indexed(old).outcome == "indexed"
        owner = BoundShelf(shelf.local_binding(), shelf)
        epoch = owner.enable_vector_feed().epoch
        assert epoch
        calls = len(embedder.calls)

        # Keep background cleanup from reclaiming the withdrawn row before erasure.
        monkeypatch.setattr(cleanup, "wake", lambda shelf: None)
        new = table.insert({"body": "lingonberrypayload"})
        assert not table.get(new.row_id).attachments and len(embedder.calls) == calls
        with cleanup.ledger(shelf.root) as db:
            current = row_index.source.get_table(shelf._handle, table.table_id)
            assert row_index._through(db, current) < new.sequence
            assert not row_index._record(db, table.table_id, row_index.source.row_key(new.row_id))
        erased = table.delete(new.row_id, if_version=1)
        assert shelf.row_operation(erased.operation_id).redacted
        assert owner.vector_status().epoch == epoch, "unused row reset the vector feed"
        assert not _contains(shelf.root, b"lingonberrypayload", new.row_id.encode())

        edited = table.update(old.row_id, {"body": "huckleberrypayload"}, if_version=1)
        assert shelf.wait_indexed(edited).outcome == "pending"
        assert not shelf.search(
            "bilberrypayload", embedder=embedder, reranker=OverlapReranker(), include_rows=True
        ).hits
        table.delete(old.row_id, if_version=edited.version)
        assert owner.vector_status().epoch != epoch
    with open_shelf(shelf.root) as fresh:
        assert not _contains(
            fresh.root, b"bilberrypayload", b"huckleberrypayload", old.row_id.encode()
        )
        assert fresh.verify().ok


def test_selected_values_only_in_embedding_and_one_union_rerank(tmp_path):
    """One mixed rank pass. The file-only route must not disclose the row to its scorer."""
    (first, second), settings = make_shelves(tmp_path, ["one", "two"])
    sent = []

    class Capture(OverlapReranker):
        def score(self, query, texts):
            sent.append(tuple(texts))
            return super().score(query, texts)

    with first, second:
        table = first.create_table(
            "messages",
            columns=(Column("who"), Column("body"), Column("owner")),
            searchable=("body", "who"),
        )
        row = table.insert({"who": "Pat", "body": "ferry crossing", "owner": "undisclosed"})
        em = HashEmbedder()
        first.reconcile(settings, embedder=em)
        inputs = em.calls.copy()
        second.add("harbour.txt", b"ferry timetable")
        second.reconcile(settings, embedder=em)
        stack = open_stack([first, second])
        providers = dict(embedder=em, reranker=Capture())
        ordinary = stack.search("ferry", **providers)
        both = stack.search("ferry", include_rows=True, **providers)
        hits = [h for h in both.hits if isinstance(h, RowHit)]
        text = "who: Pat\nbody: ferry crossing"
        assert (
            len(inputs) == 1
            and inputs[0][0].startswith(f"rows/{table.table_id}/")
            and inputs[0][0].endswith("\n\n" + text)
            and len(sent) == 2
            and all(isinstance(h, Hit) for h in ordinary.hits)
            and "crossing" not in str(sent[0])
            and any(isinstance(h, Hit) for h in both.hits)
            and [(h.row_id, h.version, h.chunk) for h in hits] == [(row.row_id, 1, text)]
            and "undisclosed" not in str((inputs, sent, both))
        ), "row projection or routing disclosed the wrong text"


def test_withdrawal_during_rerank_stops_retry_and_late_hit(tmp_path, monkeypatch):
    monkeypatch.setattr(cleanup, "_DELAY", 3600)
    shelf, settings = make_shelf(tmp_path)
    sent = []
    with shelf:
        messages = _messages(shelf)
        item = messages.insert({"body": "secretash"})
        other = _messages(shelf, "public").insert({"body": "common ash"})
        em = HashEmbedder()
        shelf.reconcile(settings, embedder=em)

        class Withdraw(OverlapReranker):
            def score(self, query, texts):
                sent.append(tuple(texts))
                messages.select_columns(())
                try:
                    check_scope()
                except WaitInterrupted:
                    pass
                else:
                    sent.append(tuple(texts))
                return super().score(query, texts)

        result = shelf.search("ash", embedder=em, reranker=Withdraw(), include_rows=True)
        pending = shelf.cleanup_status().pending
    with open_shelf(shelf.root) as again:
        again.drain_cleanup()
        assert (
            len(sent),
            "secretash" in str(sent),
            [h.row_id for h in result.hits],
            result.indexing,
            pending,
            again.table("messages").get(item.row_id).values,
            _contains(again.palace_store, b"secretash"),
        ) == (1, True, [other.row_id], True, 1, {"body": "secretash"}, []), (
            "withdrawal failed to fence a retry or a late search result"
        )


def _stop_before_indexing(root, row_id, operation_id):
    import os
    from pathlib import Path

    def offline(*args, **kwargs):
        raise OSError("index discovery unavailable")

    with open_shelf(Path(root)) as owner:
        row_index._sync = offline
        updated = owner.table("messages").update(
            row_id, {"body": "mallow"}, if_version=1, operation_id=operation_id
        )
        if updated.version == 2:
            os._exit(78)


def _worker_passes(shelf, monkeypatch):
    """Count completed calls made by the worker without causing a pass."""
    completed = threading.Semaphore(0)
    reconcile = shelf.reconcile_rows

    def observed(**kwargs):
        try:
            return reconcile(**kwargs)
        finally:
            completed.release()

    monkeypatch.setattr(shelf, "reconcile_rows", observed)
    return completed.acquire


def test_row_commit_survives_offline_index_discovery(tmp_path, monkeypatch):
    """A derived cursor write after commit can fail the reply and hide missed work."""
    import os
    import subprocess
    import sys
    from pathlib import Path

    shelf, settings = make_shelf(tmp_path)
    embedder = HashEmbedder()
    operation = identifier()
    with shelf:
        first = _messages(shelf).insert({"body": "foxglove"})
        shelf.reconcile(settings, embedder=embedder)
        assert shelf.wait_indexed(first).outcome == "indexed"
        revision = shelf.revision

    writer = subprocess.run(
        [
            sys.executable,
            "-c",
            "from tests.test_tables import _stop_before_indexing; import sys; "
            "_stop_before_indexing(*sys.argv[1:])",
            str(shelf.root),
            first.row_id,
            operation,
        ],
        env=dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1])),
        timeout=30,
    )
    assert writer.returncode == 78, "row commit depended on index discovery"

    with open_shelf(shelf.root) as fresh:
        messages = fresh.table("messages")
        assert messages.get(first.row_id).values == {"body": "mallow"}
        saved = fresh.row_operation(operation)
        assert saved and saved.version == 2
        status = fresh.index_status()
        (behind,) = status.tables
        assert status.shelf_id == saved.shelf_id and status.revision == revision
        assert status.lagging and behind.table_id == saved.table_id
        assert behind.pending == 1 and behind.indexed_through < behind.sequence == saved.sequence

        def search():
            result = fresh.search(
                "mallow", embedder=embedder, reranker=OverlapReranker(), include_rows=True
            )
            return [(hit.row_id, hit.version) for hit in result.hits]

        assert fresh.wait_indexed(saved).outcome == "pending" and not search()
        wait_for_pass = _worker_passes(fresh, monkeypatch)
        with fresh.row_worker(embedder=embedder, coalesce=0.01):
            wait_for_pass()
            assert fresh.wait_indexed(saved).outcome == "indexed"
        (current,) = fresh.index_status().tables
        assert (
            current.pending == 0 and current.indexed_through == current.sequence == saved.sequence
        )
        assert search() == [(first.row_id, 2)] and fresh.verify().ok
        assert (
            messages.update(first.row_id, {"body": "mallow"}, if_version=1, operation_id=operation)
            == saved
        )


def test_row_publication_allows_source_edits_but_fences_erasure(tmp_path, monkeypatch):
    """A paused local index write must not hold up a row edit or a file add."""
    shelf, settings = make_shelf(tmp_path)
    embedder = HashEmbedder()
    holding_source_lock, release = Future(), threading.Event()
    publish = row_index.commit_plan

    def paused(*args, **kwargs):
        # Check ownership on the publishing thread. Another thread may be using the shelf.
        holding_source_lock.set_result(shelf._mutex._is_owned())
        release.wait()
        return publish(*args, **kwargs)

    with shelf:
        messages = _messages(shelf)
        row = messages.insert({"body": "willow"})
        other = messages.insert({"body": "elm"})
        shelf.reconcile(settings, embedder=embedder)
        pending = messages.update(row.row_id, {"body": "poplar"}, if_version=1)

        def edit():
            changed = messages.update(other.row_id, {"body": "cedar"}, if_version=1)
            latest = messages.update(row.row_id, {"body": "spruce"}, if_version=pending.version)
            added = shelf.add("notes.txt", b"observations")
            assert shelf.download(added.entry_id) == b"observations"
            assert messages.get(row.row_id).values == {"body": "spruce"}
            return changed, latest

        with monkeypatch.context() as fault, ThreadPoolExecutor(2) as pool:
            fault.setattr(row_index, "commit_plan", paused)
            worker = pool.submit(shelf.reconcile_rows, embedder=embedder, limit=1)
            try:
                assert not holding_source_lock.result(), "index publication blocked source edits"
                changed, latest = pool.submit(edit).result()
                assert (
                    _code(lambda: messages.delete(row.row_id, if_version=latest.version))
                    == "writer-busy"
                )
            finally:
                release.set()
            worker.result()

        (progress,) = shelf.index_status().tables
        assert progress.indexed_through < progress.sequence == latest.sequence
        assert shelf.wait_indexed(pending).outcome == "superseded"
        assert shelf.wait_indexed(latest).outcome == "pending"
        assert shelf.wait_indexed(changed).outcome == "pending"
        result = shelf.search(
            "poplar", include_rows=True, embedder=embedder, reranker=OverlapReranker()
        )
        assert not result.hits
        shelf.reconcile(settings, embedder=embedder)
        assert shelf.wait_indexed(latest).outcome == "indexed"
        assert shelf.wait_indexed(changed).outcome == "indexed"
        assert shelf.verify().ok


def test_worker_does_not_publish_a_deleted_row(tmp_path, monkeypatch):
    """The provider holds neither the shelf mutex nor the writer during its wait."""
    shelf, _ = make_shelf(tmp_path)
    entered, release = threading.Event(), threading.Event()
    retries = []
    wait_for_pass = _worker_passes(shelf, monkeypatch)

    class Slow(HashEmbedder):
        def embed(self, texts):
            entered.set()
            release.wait()
            try:
                check_scope()
            except WaitInterrupted:
                pass
            else:
                retries.extend(texts)
            return super().embed(texts)

    with shelf:
        messages = _messages(shelf)
        row = messages.insert({"body": "oriole"})
        with shelf.row_worker(embedder=Slow(), limit=1, coalesce=0.01):
            try:
                entered.wait()
                late = messages.insert({"body": "waxwing"})
                erased = messages.delete(row.row_id, if_version=row.version)
            finally:
                release.set()
            # The worker takes one row per pass. Let both real passes finish.
            wait_for_pass()  # the paused job
            wait_for_pass()  # the surviving row
            live = shelf.wait_indexed(late)
        assert (
            live.outcome,
            shelf.wait_indexed(erased).outcome,
            "oriole" in str(retries),
            _contains(shelf.root, b"oriole", row.row_id.encode()),
            shelf.verify().ok,
        ) == ("indexed", "retired", False, [], True), "late work revived a deleted row"


def test_recover_a_committed_projection_but_repair_a_missing_one(tmp_path, monkeypatch):
    shelf, _ = make_shelf(tmp_path)
    em = HashEmbedder()
    with shelf:
        first = _messages(shelf).insert({"body": "tidal zone"})

        def stop(*args, **kwargs):
            raise OSError("acknowledgement lost")

        with monkeypatch.context() as fault:
            fault.setattr(row_index, "_acknowledge", stop)
            try:
                shelf.reconcile_rows(embedder=em)
            except OSError:
                pass
    with open_shelf(shelf.root) as again:
        recovered = again.reconcile_rows(embedder=em)
        healthy = again.wait_indexed(first)
        for file in again.chunks_db.parent.glob("chunks.sqlite*"):
            file.unlink()
        missing = again.wait_indexed(first)
        repaired = again.reconcile_rows(embedder=em)
        assert (
            recovered.provider_calls,
            healthy.outcome,
            missing.outcome,
            repaired.provider_calls,
            again.wait_indexed(first).outcome,
            len(em.calls),
        ) == (0, "indexed", "failed", 1, "indexed", 2), (
            "progress confused a lost acknowledgement with a lost index"
        )


def test_uncertain_delivery_requires_an_explicit_retry(tmp_path):
    class Unknown(HashEmbedder):
        def embed(self, texts):
            raise OSError("private provider diagnostic")

    fixture = consumer_fixture(tmp_path)
    try:
        shelf = fixture.reopen()
        item = _messages(shelf).insert({"body": "seabird"})
        shelf.reconcile_rows(embedder=Unknown())
        shelf = fixture.reopen()
        outcome = shelf.wait_indexed(item)
        em = HashEmbedder()
        held = shelf.reconcile_rows(embedder=em)
        permitted = shelf.reconcile_rows(embedder=em, retry_uncertain=True)
        assert (
            outcome.outcome,
            outcome.reason,
            held.tables[0].uncertain,
            held.provider_calls,
            permitted.provider_calls,
            shelf.wait_indexed(item).outcome,
        ) == ("failed", "callback-failed", 1, 0, 1, "indexed"), (
            "reopening silently retried an uncertain dispatch"
        )
    finally:
        fixture.close()


def test_portable_seal_covers_unindexed_cells(tmp_path):
    """A changed cell need not move the namespace revision, entry snapshot or index."""
    shelf, settings = make_shelf(tmp_path)
    with shelf:
        table = shelf.create_table(
            "events", columns=(Column("title"), Column("private")), searchable=("title",)
        )
        item = table.insert({"title": "canyon", "private": "ridge"})
        shelf.reconcile(settings, embedder=HashEmbedder())
        shelf.seal()
    copy = tmp_path / "copy"
    shutil.copytree(shelf.root, copy)
    original = inventory(copy)
    with open_shelf(copy) as portable:
        found = portable.search(
            "canyon", include_rows=True, embedder=HashEmbedder(), reranker=OverlapReranker()
        )
        intact = portable.verify_seal().ok
    unchanged = original == inventory(copy)
    # Damage only the disposable transfer copy, outside any reader's lifetime.
    db = sqlite3.connect(copy / "namespace" / "namespace.sqlite")
    try:
        with db:
            db.execute(
                "UPDATE live_rows SET cells=replace(cells,'ridge','river') WHERE row_id=?",
                (item.row_id,),
            )
    finally:
        db.close()
    with open_shelf(copy) as changed:
        assert (intact, unchanged, [h.row_id for h in found.hits], changed.verify_seal().ok) == (
            True,
            True,
            [item.row_id],
            False,
        ), "a sealed transfer missed a change to an unindexed cell"


def test_a_search_selection_receipt_only_waits_for_its_own_changes(tmp_path):
    """An unrelated later insert cannot reopen a settled selection."""
    shelf, _ = make_shelf(tmp_path)
    with shelf:
        table = shelf.create_table("notes", columns=(Column("body"),))
        table.insert({"body": "heron"})
        selected = table.select_columns(("body",))
        before = shelf.wait_indexed(selected)
        shelf.reconcile_rows(embedder=HashEmbedder())
        settled = shelf.wait_indexed(selected)
        later = shelf.table("notes").insert({"body": "dove"})
        assert (
            before.outcome,
            settled.outcome,
            shelf.wait_indexed(selected).outcome,
            shelf.wait_indexed(later).outcome,
        ) == ("pending", "indexed", "indexed", "pending"), (
            "a later insert changed a settled selection outcome"
        )


def test_known_response_at_a_busy_writer_can_resume(tmp_path, monkeypatch):
    """Only the index writer timed out. The provider already returned."""
    shelf, _ = make_shelf(tmp_path)
    em = HashEmbedder()

    def occupied(*args, **kwargs):
        raise row_index.WriterLockTimeout("busy")

    with shelf:
        row = _messages(shelf).insert({"body": "sandbar"})
        with monkeypatch.context() as fault:
            fault.setattr(row_index, "writer_lock", occupied)
            busy = _code(lambda: shelf.reconcile_rows(embedder=em))
        state = shelf.index_status().tables[0]
        waiting = shelf.wait_indexed(row)
    with open_shelf(shelf.root) as again:
        resumed = again.reconcile_rows(embedder=em)
        assert (
            busy,
            state.uncertain,
            waiting.outcome,
            resumed.provider_calls,
            again.wait_indexed(row).outcome,
        ) == ("writer-busy", 0, "pending", 1, "indexed"), (
            "a completed call became an uncertain dispatch"
        )


def test_the_file_receipt_survives_a_busy_row_pass(tmp_path):
    """Run a file pass inside an explicit row call, when no resident worker exists."""
    shelf, settings = make_shelf(tmp_path)
    op = identifier()
    delivered = []

    def files():
        return shelf.reconcile(settings, operation_id=op, embedder=HashEmbedder())

    class Concurrent(HashEmbedder):
        def embed(self, texts):
            delivered.append(files().replayed)
            return super().embed(texts)

    with shelf:
        row = _messages(shelf).insert({"body": "cormorant"})
        shelf.add("notes.txt", b"white ibis")
        shelf.reconcile_rows(embedder=Concurrent())
        assert (delivered, files().replayed, shelf.wait_indexed(row).outcome) == (
            [False],
            True,
            "indexed",
        ), "row admission hid a completed file result"


def test_row_throttle_stops_admission_and_survives_reopen(tmp_path):
    from tests.test_consumer_search import _failure, _RemoteEmbedder

    shelf, _ = make_shelf(tmp_path)
    with shelf:
        table = _messages(shelf)
        items = [table.insert({"body": word}) for word in ("foam", "spray")]
        em = _RemoteEmbedder(_failure("throttled", "rejected", hint=600.0))
        state = shelf.reconcile_rows(embedder=em).tables[0]
    with open_shelf(shelf.root) as again:
        retry = again.reconcile_rows(embedder=HashEmbedder())
        waits = [again.wait_indexed(r) for r in items]
        assert (
            em.attempts == 1
            and state.last_failure == "provider-throttled"
            and state.retry_after is not None
            and state.retry_after > 500
            and retry.provider_calls == 0
            and all(w.outcome == "pending" for w in waits)
            and any(w.reason == "provider-throttled" for w in waits)
        ), "a rejected call lost its backoff or its pending outcome"


def test_a_seal_cannot_settle_a_pending_withdrawal(tmp_path, monkeypatch):
    from biblios import IndexLagError, SealedShelfError

    monkeypatch.setattr(cleanup, "_DELAY", 3600)
    shelf, settings = make_shelf(tmp_path)
    with shelf:
        table = _messages(shelf)
        table.insert({"body": "reefs"})
        shelf.reconcile(settings, embedder=HashEmbedder())
        selected = table.select_columns(())
        refused = locked = False
        try:
            shelf.seal()
        except IndexLagError:
            refused = True
        if refused:
            shelf.drain_cleanup()
            shelf.seal()
        try:
            shelf.table("messages").insert({"body": "sealed"})
        except SealedShelfError:
            locked = True
        assert (refused, locked, shelf.wait_indexed(selected).outcome) == (True, True, "retired"), (
            "a seal admitted unsettled work or a later row write"
        )


def test_numbered_row_parts_retire_together(tmp_path, monkeypatch):
    monkeypatch.setattr(cleanup, "_DELAY", 3600)
    shelf, _ = make_shelf(tmp_path)
    providers = dict(embedder=HashEmbedder(), reranker=OverlapReranker())
    with shelf:
        table = _messages(shelf)
        row = table.insert({"body": "albatross at sea. " * 800})
        shelf.reconcile_rows(embedder=providers["embedder"])
        hits = shelf.search("albatross", include_rows=True, limit=20, **providers).hits
        withdrawn = table.update(row.row_id, {"body": " "}, if_version=1)
        shelf.reconcile_rows(embedder=providers["embedder"])
        assert (
            len(hits) > 1
            and sorted((h.part, h.parts) for h in hits)
            == [(p, len(hits)) for p in range(1, len(hits) + 1)]
            and {h.row_id for h in hits} == {row.row_id}
            and shelf.wait_indexed(withdrawn).outcome == "retired"
            and not _contains(shelf.palace_store, b"albatross")
            and shelf.verify().ok
        ), "a long row lost part identity or left a retired part behind"


def test_a_folded_table_name_can_prevent_attachment_release(tmp_path):
    """Preflight has to check the name that will survive the real operation."""
    shelf, _ = make_shelf(tmp_path)
    with shelf:
        link = _file(shelf, "plover.bin", b"tide")
        table = _messages(shelf, link.cas_id.upper())
        item = table.insert({"body": "lagoon"}, attachments=(link,))
        result = _code(lambda: table.delete(item.row_id, if_version=1))
        assert (
            result == "namespace-dependency-conflict"
            and table.get(item.row_id).attachments == (link,)
            and shelf.download(link.entry_id) == b"tide"
            and not shelf.cleanup_status().pending
        ), "a folded name stranded the release after the source commit"


def test_a_refused_sweep_leaves_the_request_available(tmp_path):
    """An explicit sweep includes rows. Refuse busy admission before committing files."""
    shelf, settings = make_shelf(tmp_path)
    op = identifier()
    attempts = []

    def sweep():
        return shelf.reconcile(settings, embedder=HashEmbedder(), sweep=True, operation_id=op)

    class Concurrent(HashEmbedder):
        def embed(self, texts):
            attempts.append(_code(sweep))
            return super().embed(texts)

    with shelf:
        row = _messages(shelf).insert({"body": "low tide"})
        shelf.reconcile_rows(embedder=Concurrent())
        delivered = sweep()
        assert (attempts, delivered.replayed, shelf.wait_indexed(row).outcome) == (
            ["row-worker-busy"],
            False,
            "indexed",
        ), "a refused sweep consumed its only file receipt"


def test_pending_attachment_release_blocks_access_until_recovered(tmp_path, monkeypatch):
    """A row receipt commits erasure even if disposal subsequently refuses."""
    shelf, _ = make_shelf(tmp_path)
    with shelf:
        table = _messages(shelf)
        file = _file(shelf, "private.txt", b"private attachment")
        row = table.insert({"body": "private"}, attachments=(file,))
        op = identifier()

        def conflict(*args):
            raise ConsumerError("namespace-dependency-conflict", stage="history")

        with monkeypatch.context() as fault:
            fault.setattr(cleanup, "_finish_erasure", conflict)
            assert _code(lambda: table.delete(row.row_id, if_version=1, operation_id=op)) == (
                "cleanup-recovery-required"
            )
            try:
                with open_shelf(shelf.root) as unfinished:
                    exposed = unfinished.download(file.entry_id)
            except ConsumerError as error:
                exposed = error.effect
            assert exposed == "recovery-required", "committed erasure exposed the last attachment"
    with open_shelf(shelf.root) as recovered:
        assert recovered.row_operation(op).redacted and not list(recovered.files())
