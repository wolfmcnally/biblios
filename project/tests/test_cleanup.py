"""Irreversible removal, authenticated replacement and disposal of private content."""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import replace

import pytest
from castle import cas
from castle.namespace import MutationRequest, execute_namespace, namespace_operation
from palace.index.pacing import WaitInterrupted, check_scope

from biblios import cleanup, history, open_shelf, open_stack
from biblios.control import ConsumerError
from biblios.curation import (
    CurationRequest,
    DeleteEntry,
    ImportFolder,
    ImportItem,
    ReplaceContent,
    TakeSnapshot,
)
from biblios.testing import HashEmbedder, OverlapReranker
from tests.consumer_fixtures import ADDED, consumer_fixture, identifier
from tests.support import legacy_remove, make_shelf, make_shelves


@pytest.mark.parametrize("case", ["replace", "restore", "edited", "mismatch"])
def test_cleanup_after_a_first_write_preserves_only_unrelated_bytes(tmp_path, monkeypatch, case):
    """Cleanup between a first write and retry erased its origin, stranding the replacement."""
    from biblios import core

    monkeypatch.setattr(cleanup, "wake", lambda shelf: None)
    shelf, settings = make_shelf(tmp_path)
    with shelf:
        entry = shelf.add("a.txt", b"obsolete lilac").entry_id
        path = shelf.mirror_path(entry)
        materialize = core._Run._materialize

        def replace_after_write(run, prepared, target):
            materialize(run, prepared, target)
            shelf.update("a.txt", b"current jasmine")

        with monkeypatch.context() as race:
            race.setattr(core._Run, "_materialize", replace_after_write)
            first = shelf.reconcile(settings, embedder=HashEmbedder())
        assert first.outcome(entry).code == "stale-view"
        assert b"obsolete lilac" in path.read_bytes()
        if case == "restore":
            shelf.update("a.txt", b"obsolete lilac")
        if case in {"edited", "mismatch"}:
            path.write_bytes(b"my own text")
        if case == "mismatch":
            from contextlib import closing

            from biblios.derived import VolatileStore

            with closing(VolatileStore(shelf.palace_store, read_only=False)) as queue:
                changed = queue.conn.execute(
                    "UPDATE grants SET intended_mirror_sha256=? WHERE state='materializing'",
                    (hashlib.sha256(path.read_bytes()).hexdigest(),),
                )
                assert changed.rowcount == 1
        shelf.drain_cleanup()

    with open_shelf(shelf.root) as fresh:
        result = fresh.reconcile(settings, embedder=HashEmbedder())
        if case in {"edited", "mismatch"}:
            assert path.read_bytes() == b"my own text", "edited bytes lost"
            assert result.outcome(entry).outcome == "isolated:mirror-user-owned"
        else:
            assert result.outcome(entry).outcome == "searchable", "stranded first mirror"
            expected = b"obsolete lilac" if case == "restore" else b"current jasmine"
            assert expected in path.read_bytes()
            assert fresh.verify().ok


def test_history_of_an_independent_writer_survives_a_shared_edit(tmp_path):
    """Only a superseding write of the same entry authorizes history reclamation."""
    shelf, _ = make_shelf(tmp_path)
    with shelf:
        first = shelf.add("older.txt", b"iris quartz")
        original = shelf.stat("older.txt").cas_id
        # An independent Castle client changed and logically removed its entry.
        # Only the old operation still owns the first value.
        data = b"iris saffron"
        content = "sha256:" + hashlib.sha256(data).hexdigest()
        execute_namespace(
            shelf._handle,
            MutationRequest(
                shelf._namespace_id,
                shelf._cas,
                shelf.revision,
                identifier(),
                "replace-content",
                {"entry_id": first.entry_id, "content": {"cas_id": content, "size": len(data)}},
            ),
            {content: data},
        )
        legacy_remove(shelf, "older.txt")
        shelf.add("active.txt", b"iris quartz")
        shelf.update("active.txt", b"iris emerald")
        shelf.drain_cleanup()
        shelf.remove("active.txt")
        assert (
            namespace_operation(shelf._handle, first.operation_id).state,
            cas.object_path(shelf.castle_root, original).is_file(),
        ) == ("committed", True), "cleanup erased an independent historical owner"


def test_bound_replacement_publishes_only_on_exact_writable_readmission(tmp_path, monkeypatch):
    fixture = consumer_fixture(tmp_path)
    try:
        bound = fixture.bound
        entry = bound.curate(fixture.request()).mutation.affected_entry_ids[0]
        revision = bound.view.revision
        mutation = CurationRequest(identifier(), revision, ReplaceContent(entry, b"updated"))
        manifest = (fixture.binding.root / "shelf.json").read_bytes()

        def fail(root, manifest):
            raise OSError("cannot publish")

        with monkeypatch.context() as fault:
            fault.setattr(cleanup, "_publish", fail)
            with pytest.raises(ConsumerError, match="cleanup-recovery-required"):
                bound.curate(mutation)
        assert not fixture.handle.closed
        assert namespace_operation(fixture.handle, mutation.operation_id).state == "committed"
        assert (fixture.binding.root / "shelf.json").read_bytes() == manifest
        with pytest.raises(ConsumerError):
            bound.download(entry)
        with pytest.raises(ConsumerError, match="cleanup-recovery-required"):
            fixture.reopen(read_only=True)
        with cleanup.writer(fixture.binding.root):
            with pytest.raises(ConsumerError, match="writer-busy"):
                fixture.reopen()
        assert (fixture.binding.root / "shelf.json").read_bytes() == manifest
        owner = fixture.reopen()
        assert owner.curate(mutation).replayed and owner.view.revision == revision + 1
        assert owner.download(entry) == b"updated"
        assert owner.cleanup_status().pending == 1 and owner.drain_cleanup().pending == 0
    finally:
        fixture.close()


def test_rejected_write_does_not_retain_the_old_contents(tmp_path, monkeypatch):
    """A name collision records a request without creating another owner."""
    monkeypatch.setattr(cleanup, "_DELAY", 3600)
    fixture = consumer_fixture(tmp_path)
    try:
        bound = fixture.reopen()
        create = fixture.request(data=b"golden poppy")
        entry = bound.curate(create).mutation.affected_entry_ids[0]
        source = bound.resolve(entry).cas_id
        prior = next(item for item in bound.retained() if item.cas_id == source)
        try:
            bound.curate(fixture.request(data=create.action.data))
        except ConsumerError as error:
            refused = error.code
        else:
            refused = None
        bound.curate(
            CurationRequest(identifier(), bound.view.revision, ReplaceContent(entry, b"blue flax"))
        )
        try:
            bound.read_retained(prior)
        except ConsumerError as error:
            revoked = error.code
        else:
            revoked = None
        assert (refused, revoked, bound.download(entry)) == (
            "namespace-name-conflict",
            "retained-reference-invalid",
            b"blue flax",
        ), "a rejected write kept superseded content readable"
    finally:
        fixture.close()


def test_one_import_can_span_two_cleanup_batches(tmp_path, monkeypatch):
    """One folder receipt can name files with different retirement schedules."""
    monkeypatch.setattr(cleanup, "_BATCH", 1)
    monkeypatch.setattr(cleanup, "_DELAY", 3600)
    fixture = consumer_fixture(tmp_path)
    try:
        bound = fixture.reopen()
        root = fixture.root_id
        first, second = identifier(), identifier()
        files = (
            ImportItem(first, root, "one.txt", b"jasper", "text/plain", ADDED),
            ImportItem(second, root, "two.txt", b"opal", "text/plain", ADDED),
        )
        bound.curate(CurationRequest(identifier(), bound.view.revision, ImportFolder(root, files)))
        obsolete = {bound.resolve(item.entry_id).cas_id for item in files}
        for entry, data in ((first, b"cobalt"), (second, b"onyx")):
            bound.curate(
                CurationRequest(identifier(), bound.view.revision, ReplaceContent(entry, data))
            )
        # The current versions must stay in the snapshot. Retiring a file
        # only in an ownership preview must not withdraw that membership.
        bound.curate(CurationRequest(identifier(), bound.view.revision, TakeSnapshot()))
        exposed = {ref.cas_id for ref in bound.retained()} & obsolete
        state = bound.drain_cleanup()
        residue = {
            cid for cid in obsolete if cas.object_path(bound.binding.castle_root, cid).exists()
        }
        members = [
            {row["entry_id"] for row in snap.view.manifest["entries"] if row["cas_id"]}
            for snap in bound.history_inventory().snapshots
        ]
        assert (
            exposed,
            state,
            residue,
            members,
            bound.download(first),
            bound.download(second),
        ) == (
            set(),
            cleanup.CleanupStatus(),
            set(),
            [{first, second}],
            b"cobalt",
            b"onyx",
        ), "one import stranded a retired version or discarded its sibling"
    finally:
        fixture.close()


def test_repeated_values_recover_across_batches_without_resurrection(tmp_path, monkeypatch):
    """Recovering one committed batch must preserve work queued for later batches."""
    monkeypatch.setattr(cleanup, "_BATCH", 2)
    monkeypatch.setattr(cleanup, "_DELAY", 3600)
    shelf, _ = make_shelf(tmp_path)
    with shelf:
        start = shelf.add("note.txt", b"first")
        for word in ("second", "third", "first", "last"):
            shelf.update("note.txt", word.encode(), operation_id=word)
        with monkeypatch.context() as patch:

            def interrupted(*args):
                raise OSError("cutover committed before disposition")

            patch.setattr(history, "_finish", interrupted)
            try:
                shelf.drain_cleanup()
            except ConsumerError as error:
                failure = error.code
            else:
                failure = None
    with open_shelf(shelf.root) as reopened:
        pending = reopened.drain_cleanup().pending
        again = reopened.update("note.txt", b"first", operation_id="first")
        obsolete = [
            word
            for word in (b"first", b"second", b"third")
            if cas.object_path(
                reopened.castle_root, "sha256:" + hashlib.sha256(word).hexdigest()
            ).exists()
        ]
        assert (failure, pending, again.redacted, reopened.download(start.entry_id), obsolete) == (
            "cleanup-recovery-required",
            0,
            True,
            b"last",
            [],
        ), "recovery lost the latest value or revived history"


def test_a_local_binding_follows_only_its_own_verified_store_switch(tmp_path):
    """A directory owner and its admitted facades must agree after Delete."""
    from biblios import BoundShelf

    shelf, _ = make_shelf(tmp_path)
    with shelf:
        first = shelf.add("first.txt", b"first").entry_id
        shelf.add("second.txt", b"second")
        kept = shelf.add("kept.txt", b"retained").entry_id
        initial = shelf.local_binding()
        owner = BoundShelf(initial, shelf)
        observer = BoundShelf(initial, shelf)
        reader = BoundShelf(replace(initial, access="read-only"), shelf)
        other = BoundShelf(replace(initial, palace_root=shelf.root / "other"), shelf)
        with pytest.raises(ConsumerError, match="binding-mismatch"):
            other.resolve(first)
        request = CurationRequest(identifier(), shelf.revision, DeleteEntry(first))
        owner.curate(request)
        assert owner.binding == observer.binding == shelf.local_binding() != initial
        assert reader.binding == replace(initial, access="read-only")
        assert observer.operation(request.operation_id).state == "retired"
        assert observer.curate(request).replayed
        assert shelf.revision == request.expected_revision + 1
        stale = BoundShelf(initial, shelf)
        for refused in (reader, stale):
            with pytest.raises(ConsumerError, match="read-only|binding-mismatch"):
                refused.curate(CurationRequest(identifier(), shelf.revision, DeleteEntry(kept)))
        shelf.remove("second.txt", operation_id="remove-second")
        assert owner.binding == observer.binding == shelf.local_binding()
        assert owner.curate(request).replayed
        assert [item.entry_id for item in owner.files()] == [kept]
        assert owner.download(kept) == b"retained"
        assert owner.view.revision == request.expected_revision + 2
    with open_shelf(shelf.root) as fresh:
        assert [item.entry_id for item in fresh.files()] == [kept]
        assert fresh.revision == request.expected_revision + 2


def test_snapshot_replacement_and_final_owner_bound_replay(tmp_path):
    """Remove the snapshot member but preserve its sibling and the retry boundary."""
    fixture = consumer_fixture(tmp_path)
    try:
        bound = fixture.reopen()
        create = fixture.request(data=b"unique moonstone content")
        first = bound.curate(create).mutation.affected_entry_ids[0]
        second = bound.curate(
            fixture.request("copy.txt", data=create.action.data)
        ).mutation.affected_entry_ids[0]
        content = bound.resolve(first).cas_id
        snapshot = bound.curate(
            CurationRequest(identifier(), bound.view.revision, TakeSnapshot())
        ).mutation.snapshot
        remove = CurationRequest(identifier(), bound.view.revision, DeleteEntry(first))
        bound.curate(remove)
        members = {e["entry_id"] for e in bound.snapshot(snapshot.snapshot_id).manifest["entries"]}
        kept = bound.download(second)
        bound.curate(CurationRequest(identifier(), bound.view.revision, DeleteEntry(second)))
        replay = bound.curate(remove)
        try:
            bound.curate(replace(remove, action=DeleteEntry(second)))
        except ConsumerError as error:
            changed = error.code
        else:
            changed = None
        assert (
            first in members,
            second in members,
            kept,
            replay.redacted,
            changed,
            bound.files(),
            cas.object_path(bound.binding.castle_root, content).exists(),
        ) == (False, True, create.action.data, True, "namespace-operation-conflict", (), False), (
            "bound removal violated ownership or replay"
        )
    finally:
        fixture.close()


def test_delete_retires_an_unpublished_excision_checkpoint(tmp_path, monkeypatch):
    """A partial excision marker can survive a stop before dispatch and name deleted data."""
    from biblios import BoundShelf

    shelf, _ = make_shelf(tmp_path)
    with shelf:
        selected = shelf.add("selected.txt", b"low tide").entry_id
        kept = shelf.add("kept.txt", b"high tide").entry_id
        bound = BoundShelf(shelf.local_binding(), shelf)
        content = bound.resolve(selected).cas_id
        revision = shelf.revision
        request = history.ExcisionRequest(
            identifier(),
            revision,
            history.ExcisionSelection((content,), (selected,)),
            (),
            shelf.root / "successor",
        )
        exact = bound.preview_excision(request).request
        marker = shelf.palace_store / "consumer-excision.json"
        staging = marker.with_suffix(".partial")
        replace_file = os.replace

        def stop(source, destination):
            if destination == marker:
                raise OSError("stopped before publication")
            replace_file(source, destination)

        with monkeypatch.context() as fault:
            fault.setattr(os, "replace", stop)
            with pytest.raises(ConsumerError, match="checkpoint-write-failed"):
                bound.excise(exact)
        original = staging.read_bytes()
        assert selected.encode() in original and content.encode() in original
        assert not marker.exists() and bound.operation(exact.operation_id).state == "unknown"

    with open_shelf(shelf.root) as owner:
        assert owner.revision == revision and owner.download(selected) == b"low tide"
        owner.remove("selected.txt", operation_id="tide")
        assert not staging.exists(), "unpublished excision survived removal"
        # An earlier release could return success while leaving this exact file.
        staging.write_bytes(original)
    with open_shelf(shelf.root) as owner:
        assert owner.remove("selected.txt", operation_id="tide").replayed
        assert not staging.exists(), "an earlier receipt hid an unpublished excision"
        assert owner.revision == revision + 1 and owner.download(kept) == b"high tide"


def test_interrupted_first_excision_blocks_directory_until_explicit_recovery(tmp_path, monkeypatch):
    """The first bound purge on an old directory can switch stores before it finishes."""
    from castle.namespace_environment import LocalSession

    fixture = consumer_fixture(tmp_path)
    try:
        bound = fixture.reopen()
        layout = bound.binding
        entry = bound.curate(fixture.request()).mutation.affected_entry_ids[0]
        kept = bound.curate(
            fixture.request("other.txt", b"winter ash")
        ).mutation.affected_entry_ids[0]
        active = layout.root / "next-store"
        selection = history.ExcisionSelection((bound.resolve(entry).cas_id,), (entry,))
        request = bound.preview_excision(
            history.ExcisionRequest(identifier(), bound.view.revision, selection, (), active)
        ).request
        settle = cleanup.external

        def interrupted(*args):
            settle(*args)
            # A 1.0.2 pending marker carries no local recovery authority.
            marker = layout.palace_root / "consumer-excision.json"
            legacy = json.loads(marker.read_text())
            for key in (
                "expected",
                "local_digest",
                "namespace",
                "predecessor",
                "previous",
                "revision",
                "shelf",
            ):
                legacy.pop(key, None)
            marker.write_text(json.dumps(legacy))
            raise OSError("stopped after recording the successor")

        with monkeypatch.context() as patch:
            patch.setattr(cleanup, "external", interrupted)
            try:
                bound.excise(request)
            except ConsumerError as error:
                failure = error.code
            else:
                failure = None
        try:
            with open_shelf(layout.root):
                blocked = None
        except ConsumerError as error:
            blocked = error.code
        session = LocalSession(
            layout.namespace_root, layout.castle_root, layout.root / "namespace.lock"
        )
        history.recover_excision(layout, session, request)
        with open_shelf(layout.root) as current:
            assert (failure, blocked, current.castle_root, current.download(kept)) == (
                "derived-recovery-required",
                "derived-recovery-required",
                active,
                b"winter ash",
            ), "directory served an incomplete cutover or lost the active successor"
    finally:
        fixture.close()


def test_linked_index_refuses_before_cutover(tmp_path):
    """A second name can bypass path-based writer locks and alias an independent copy."""
    shelf, settings = make_shelf(tmp_path)
    with shelf:
        added = shelf.add("file.txt", b"indigo coral")
        shelf.reconcile(settings, embedder=HashEmbedder())
        alias = tmp_path / "another-name.sqlite"
        os.link(shelf.chunks_db, alias)
        before = alias.read_bytes()
        try:
            shelf.remove("file.txt")
        except ConsumerError as error:
            result = error.code, error.effect
        else:
            result = None
        assert (result, shelf.revision, alias.read_bytes() == before, shelf._closed) == (
            ("artifact-outside-domain", "none"),
            added.revision_after,
            True,
            False,
        ), "linked index admitted a destructive transition"


def test_only_current_text_reaches_a_union_rerank_and_its_retry(tmp_path, monkeypatch):
    """The first provider sees no retired version. A late correction cancels a retry."""
    monkeypatch.setattr(cleanup, "_DELAY", 3600)
    (a, b), settings = make_shelves(tmp_path, ["first", "second"])
    sent = []
    with a, b:
        a.add("old.txt", b"waterfall sunset")
        b.add("valid.txt", b"waterfall starlight")
        for shelf in (a, b):
            shelf.reconcile(settings, embedder=HashEmbedder())
        a.update("old.txt", b"waterfall dawning")

        class Correcting(OverlapReranker):
            def score(self, query, texts):
                sent.append(" ".join(texts))
                b.update("valid.txt", b"waterfall moonrise")
                try:
                    check_scope()
                except WaitInterrupted:
                    pass
                else:
                    sent.append(" ".join(texts))
                return super().score(query, texts)

        result = open_stack([a, b]).search(
            "waterfall", embedder=HashEmbedder(), reranker=Correcting()
        )
        assert (len(sent), "sunset" in str(sent), "starlight" in str(sent), result.hits) == (
            1,
            False,
            True,
            (),
        ), "superseded text survived the provider boundary"


@pytest.mark.parametrize(
    "window", ["replace", "drain", "swap", "moved", "record", "torn", "superseded", "published"]
)
def test_replacement_settles_interrupted_mirror_output(tmp_path, monkeypatch, window):
    """Neither a staged rendering nor the copy displaced by it may lose its origin."""
    from biblios import mirrors

    monkeypatch.setattr(cleanup, "wake", lambda shelf: None)
    shelf, settings = make_shelf(tmp_path)
    original = b"obsolete redbud manuscript"
    updated = b"replacement hawthorn"
    with shelf:
        missing = window in {"superseded", "published"}
        entry = shelf.add(
            "book.txt", b"prelude" if missing or window == "swap" else original
        ).entry_id
        path = shelf.mirror_path(entry)
        if missing or window in {"swap", "moved", "record"}:
            assert shelf.reconcile(settings, embedder=HashEmbedder()).accepted
        if missing:
            path.unlink()  # a replacement needs a first write despite the earlier record
        if missing or window == "swap":
            shelf.update("book.txt", original)
        source = shelf.stat("book.txt").cas_id
        if window in {"moved", "record"}:
            shelf.update("book.txt", updated)

        rename, replace_file, fdopen = mirrors._rename, os.replace, os.fdopen

        def stop_at_move(file, target, flag):
            if window in {"replace", "drain", "swap", "superseded"} and target == path:
                assert original in file.read_bytes()
                raise KeyboardInterrupt
            rename(file, target, flag)
            if window == "published" and target == path:
                assert original in target.read_bytes()
                raise KeyboardInterrupt
            if window == "moved" and ".md.retained-" in target.name:
                assert original in target.read_bytes()
                raise KeyboardInterrupt

        def stop_at_record(file, target, *args, **kwargs):
            if window == "record" and target.parent == mirrors.retention_directory(
                shelf.palace_store, entry
            ):
                assert source.encode() in file.read_bytes()
                raise KeyboardInterrupt
            return replace_file(file, target, *args, **kwargs)

        def short_write(fd, mode, *args, **kwargs):
            if window == "torn" and mode == "wb":
                with fdopen(fd, mode) as stream:
                    stream.write(original[:15])
                raise KeyboardInterrupt
            return fdopen(fd, mode, *args, **kwargs)

        with monkeypatch.context() as fault:
            fault.setattr(mirrors, "_rename", stop_at_move)
            fault.setattr(os, "replace", stop_at_record)
            fault.setattr(os, "fdopen", short_write)
            with pytest.raises(KeyboardInterrupt):
                shelf.reconcile(settings, embedder=HashEmbedder())
            if window == "drain":
                # Both versions can have grants when neither reached acceptance.
                shelf.update("book.txt", original + b" revised")
                with pytest.raises(KeyboardInterrupt):
                    shelf.reconcile(settings, embedder=HashEmbedder())

    with open_shelf(shelf.root) as owner:
        if window == "swap":
            assert owner.reconcile(settings, embedder=HashEmbedder()).accepted
        if window not in {"moved", "record"}:
            owner.update("book.txt", updated)
        if window in {"drain", "superseded"}:
            assert not owner.drain_cleanup().pending
        result = owner.reconcile(settings, embedder=HashEmbedder())
        assert result.outcome(entry).outcome == "searchable", "new output mistaken for an edit"
        assert not owner.drain_cleanup().pending

    with open_shelf(shelf.root) as owner:
        assert owner.download(entry) == updated and updated in path.read_bytes()
        assert owner.verify().ok
        leftover = [
            file.relative_to(owner.root)
            for file in owner.root.rglob("*")
            if file.is_file()
            and any(value in file.read_bytes() for value in (original[:15], source.encode()))
        ]
        assert not leftover, "retired mirror material survived"


def test_interrupted_output_on_another_device_refuses_a_substitute(tmp_path, monkeypatch):
    """A temporary name alone cannot identify output on the mirror device."""
    import stat
    from pathlib import Path

    from biblios import mirrors

    shelf, settings = make_shelf(tmp_path)
    with shelf:
        entry = shelf.add("oak.txt", b"evergreen oak").entry_id
        work = shelf.local_binding().scratch_root / "consumer"
        inspect = Path.stat
        rename = mirrors._rename
        partial = shelf.mirror_path(entry).with_suffix(".partial")
        files = []

        def separate_device(path, *args, **kwargs):
            result = inspect(path, *args, **kwargs)
            if path == work:
                fields = list(result)
                fields[stat.ST_DEV] += 1
                return os.stat_result(fields)
            return result

        def stop(file, target, flag):
            if target == partial:
                files.append(file)
                raise KeyboardInterrupt
            rename(file, target, flag)

        with monkeypatch.context() as fault:
            fault.setattr(Path, "stat", separate_device)
            fault.setattr(mirrors, "_rename", stop)
            with pytest.raises(KeyboardInterrupt):
                shelf.reconcile(settings, embedder=HashEmbedder())
        (output,) = files
        assert output.parent == shelf.mirror_root
        held = output.rename(output.parent / "held")
        output.write_bytes(b"independent notes")

    with open_shelf(shelf.root) as owner:
        with pytest.raises(ConsumerError, match="cleanup-recovery-required"):
            owner.drain_cleanup()
        assert output.read_bytes() == b"independent notes" and b"evergreen oak" in held.read_bytes()
        independent = output.rename(output.parent / "notes")
        held.rename(output)
        assert not owner.drain_cleanup().pending
        assert not output.exists() and independent.read_bytes() == b"independent notes"
        assert owner.reconcile(settings, embedder=HashEmbedder()).accepted


def test_dispose_only_proven_output_from_earlier_temporary_records(tmp_path, monkeypatch):
    """Earlier writers already moved the retained file before writing its record."""
    from biblios import mirrors

    monkeypatch.setattr(cleanup, "wake", lambda shelf: None)
    shelf, settings = make_shelf(tmp_path)
    with shelf:
        entries = {
            case: shelf.add(case + ".txt", case.encode() + b" redwood").entry_id
            for case in ("complete", "edited", "torn")
        }
        assert shelf.reconcile(settings, embedder=HashEmbedder()).accepted
        for case in entries:
            shelf.update(case + ".txt", case.encode() + b" cedar")
        assert shelf.reconcile(settings, embedder=HashEmbedder()).accepted
        copies = {}
        for case, entry in entries.items():
            (copy,) = mirrors.retained_files(shelf.mirror_root, entry)
            copies[case] = copy
            records = mirrors.retention_directory(shelf.palace_store, entry)
            old = (records / (copy.name + ".json")).rename(records / (copy.name + ".tmp"))
            if case == "torn":
                old.write_bytes(old.read_bytes()[:-4])
            elif case == "edited":
                copy.write_bytes(b"personal commentary")

    with open_shelf(shelf.root) as owner:
        assert not owner.drain_cleanup().pending
        assert not copies["complete"].exists(), "complete earlier rendering survived"
        assert copies["edited"].read_bytes() == b"personal commentary"
        assert b"torn redwood" in copies["torn"].read_bytes()
        assert owner.verify().unattributed == 2


def test_earlier_retention_of_a_restored_edit(tmp_path, monkeypatch):
    """The last accepted edit can repeat the converter output byte for byte."""
    from biblios import mirrors

    monkeypatch.setattr(cleanup, "wake", lambda shelf: None)
    shelf, settings = make_shelf(tmp_path)
    embedder = HashEmbedder()
    with shelf:
        entry = shelf.add("notes.txt", b"first snowfall").entry_id
        assert shelf.reconcile(settings, embedder=embedder).accepted
        path = shelf.mirror_path(entry)
        original = path.read_bytes()
        for body in (b"notes from the trail", original):
            path.write_bytes(body)
            assert shelf.reconcile(settings, entry_ids=(entry,), embedder=embedder).accepted
        shelf.update("notes.txt", b"new reading")
        assert shelf.reconcile(settings, embedder=embedder).accepted

        # In an older record the last indexed digest was also used for a hand edit.
        (copy,) = mirrors.retained_files(shelf.mirror_root, entry)
        proof = mirrors.retention_directory(shelf.palace_store, entry) / (copy.name + ".json")
        record = json.loads(proof.read_text())
        record["schema"] = "biblios.mirror-retained/1"
        record["recorded_mirror_sha256"] = record["mirror_sha256"]
        proof.write_text(json.dumps(record))

    with open_shelf(shelf.root) as fresh:
        assert not fresh.drain_cleanup().pending
        assert copy.is_file() and copy.read_bytes() == original, "discarded restored edit"
        # A later generated copy can still be reclaimed with the same publication history.
        fresh.update("notes.txt", b"third reading")
        assert fresh.reconcile(settings, embedder=embedder).accepted
        assert not fresh.drain_cleanup().pending
        assert mirrors.retained_files(fresh.mirror_root, entry) == [copy]
        fresh.remove("notes.txt")
        assert not copy.exists() and not proof.exists()


@pytest.mark.parametrize("case", ["accepted", "earlier", "generated"])
def test_cleanup_distinguishes_indexed_edits_from_renderings(tmp_path, monkeypatch, case):
    """An accepted hand edit can match both saved digests without being a conversion."""
    from biblios import mirrors

    monkeypatch.setattr(cleanup, "wake", lambda shelf: None)
    shelf, settings = make_shelf(tmp_path)
    edit = b"my own annotated transcript"
    with shelf:
        entry = shelf.add("book.txt", b"first chapter").entry_id
        embedder = HashEmbedder()
        assert shelf.reconcile(settings, embedder=embedder).accepted
        if case != "generated":
            shelf.mirror_path(entry).write_bytes(edit)
            assert shelf.reconcile(settings, entry_ids=(entry,), embedder=embedder).accepted
        shelf.update("book.txt", b"second chapter")
        assert shelf.reconcile(settings, embedder=embedder).accepted
        (copy,) = mirrors.retained_files(shelf.mirror_root, entry)
        proof = mirrors.retention_directory(shelf.palace_store, entry) / (copy.name + ".json")
        record = json.loads(proof.read_text())
        if case == "accepted":
            assert record["recorded_mirror_sha256"] is None, "credited edit to converter"
        if case == "earlier":
            # Older writers put the last accepted digest here even for an edit.
            record["schema"] = "biblios.mirror-retained/1"
            record["recorded_mirror_sha256"] = record["mirror_sha256"]
            proof.write_text(json.dumps(record))
        if case == "generated":
            sync = history.sync_directory

            def interrupt(directory):
                if directory == shelf.mirror_root and not copy.exists():
                    raise OSError("mirror sync failed")
                sync(directory)

            with monkeypatch.context() as fault:
                fault.setattr(history, "sync_directory", interrupt)
                with pytest.raises(ConsumerError) as failed:
                    shelf.drain_cleanup()
                assert failed.value.effect == "recovery-required"
                assert not copy.exists()
                assert proof.exists(), "lost provenance before durable removal"

    with open_shelf(shelf.root) as owner:
        assert not owner.drain_cleanup().pending
        assert owner.download(entry) == b"second chapter"
        assert b"second chapter" in owner.mirror_path(entry).read_bytes()
        if case == "generated":
            assert not proof.exists() and not mirrors.retained_files(owner.mirror_root, entry)
        else:
            assert copy.is_file() and copy.read_bytes() == edit, "lost an accepted edit"
            assert json.loads(proof.read_text())["source_cas_id"] is None
        assert owner.verify().ok


def test_removal_erases_owned_files_and_sqlite_payloads(tmp_path):
    """Check every file after close, including the retained mirror and free SQLite pages."""
    shelf, settings = make_shelf(tmp_path)
    with shelf:
        embedder = HashEmbedder()
        removed = shelf.add("private.txt", b"nightjar observatory")
        # An independent document may cite an entry. The literal UUID there is not
        # a managed reference or a reason to seal off the entire surviving shelf.
        citation = f"evergreen lighthouse {removed.entry_id}"
        shelf.add("independent.txt", citation.encode())
        shelf.reconcile(settings, embedder=embedder)
        shelf.update("private.txt", b"chaffinch conservatory")
        shelf.reconcile(settings, embedder=embedder)
        shelf.remove("private.txt")
    with open_shelf(shelf.root) as reopened:
        survivor = reopened.search("evergreen", embedder=embedder, rerank=False)
    residue = [
        path.relative_to(shelf.root)
        for path in shelf.root.rglob("*")
        if path.is_file() and any(key in path.read_bytes() for key in (b"nightjar", b"chaffinch"))
    ]
    assert (
        residue,
        {item.path for item in survivor.hits},
        any(citation in hit.chunk for hit in survivor.hits),
    ) == ([], {"independent.txt"}, True), (
        "reopened shelf leaked a version or lost an independent hit"
    )


def test_embedding_stops_between_slices_and_before_a_physical_retry(tmp_path, monkeypatch):
    """An edit from the first response supersedes the rest of the document."""
    from biblios import core

    monkeypatch.setattr(core, "EMBED_SLICE", 1)
    monkeypatch.setattr(cleanup, "_DELAY", 3600)
    shelf, settings = make_shelf(tmp_path)
    with shelf:
        entry = shelf.add("log.md", b"# Port\n\nSandbar.\n\n# Route\n\nShallows.")
        sends = []

        class Correcting(HashEmbedder):
            def embed(self, texts):
                sends.append(tuple(texts))
                if len(sends) == 1:
                    shelf.update("log.md", b"# Weather\n\nSnow.")
                    try:
                        check_scope()
                    except WaitInterrupted:
                        pass
                    else:
                        sends.append(tuple(texts))
                return super().embed(texts)

        result = shelf.reconcile(settings, embedder=Correcting())
        assert (len(sends), result.accepted, shelf.download(entry.entry_id)) == (
            1,
            (),
            b"# Weather\n\nSnow.",
        ), "a retired embedding batch was sent or published"


def test_owned_excision_recovers_from_the_saved_operation(tmp_path, monkeypatch):
    """An owner can die on either side of Castle, even on the very first cutover."""
    for side in ("before", "after", "recorded"):
        fixture = consumer_fixture(tmp_path / side)
        try:
            bound = fixture.reopen()
            layout = bound.binding
            entry = bound.curate(fixture.request()).mutation.affected_entry_ids[0]
            selection = history.ExcisionSelection((bound.resolve(entry).cas_id,), (entry,))
            request = bound.preview_excision(
                history.ExcisionRequest(
                    identifier(), bound.view.revision, selection, (), layout.root / "next"
                )
            ).request
            execute = history.execute_namespace

            def lost(*args):
                if side == "after":
                    execute(*args)
                raise OSError("lost reply")

            settle = cleanup.external

            def interrupted(*args):
                settle(*args)
                raise OSError("stopped after recording the successor")

            with monkeypatch.context() as patch:
                if side == "recorded":
                    patch.setattr(cleanup, "external", interrupted)
                else:
                    patch.setattr(history, "execute_namespace", lost)
                try:
                    bound.excise(request)
                except ConsumerError as error:
                    assert error.effect == (
                        "recovery-required" if side == "recorded" else "uncertain"
                    )
                else:
                    raise AssertionError("lost reply reported success")
            fixture.close()
            with open_shelf(layout.root) as current:
                if side == "before":
                    assert current.download(entry) == b"fixture body"
                    assert current.revision == request.expected_revision
                else:
                    assert (current.castle_root, current.ls(), current.revision) == (
                        request.successor_root,
                        [],
                        request.expected_revision + 1,
                    ), "recovery lost the committed successor"
        finally:
            fixture.close()


@pytest.mark.parametrize("case", ["exclusive", "shared", "other"])
def test_disposal_keeps_interrupted_publication_resumable(tmp_path, monkeypatch, case):
    """A store switch fences every stage. Shared versions can still lose their predecessor."""
    from biblios import BoundShelf, mirrors, pending_stages

    monkeypatch.setattr(cleanup, "wake", lambda shelf: None)
    shelf, settings = make_shelf(tmp_path)
    before = b"prior chapter"
    with shelf:
        entry = shelf.add("chapter.txt", before).entry_id
        peer = shelf.add(
            "kept.txt", before if case == "shared" else b"independent", allow_duplicate=True
        ).entry_id
        shelf.reconcile(settings, embedder=HashEmbedder())
        shelf.update("chapter.txt", b"new chapter")
        revision = shelf.revision
        binding = shelf.local_binding()
        rename = mirrors._rename

        def stop(source, target, flag):
            rename(source, target, flag)
            if flag == "swap":
                raise KeyboardInterrupt

        with monkeypatch.context() as fault:
            fault.setattr(mirrors, "_rename", stop)
            with pytest.raises(KeyboardInterrupt):
                shelf.reconcile(settings, embedder=HashEmbedder())

    with open_shelf(shelf.root) as owner:
        bound = BoundShelf(owner.local_binding(), owner)
        (pending,) = pending_stages(bound).stages
        assert pending.entry_id == entry and pending.serving
        with pytest.raises(ConsumerError, match="stage-pending") as refused:
            if case == "other":
                owner.remove("kept.txt", operation_id="discard")
            else:
                owner.drain_cleanup()
        assert refused.value.effect == "none"
        assert owner.revision == revision and owner.local_binding() == binding
        assert owner.download(peer) == (before if case == "shared" else b"independent")
        assert pending_stages(bound).stages == (pending,)
        embedder = HashEmbedder()
        resumed = owner.reconcile(settings, embedder=embedder)
        assert resumed.outcome(entry).stage_sha256 == pending.stage_sha256 and not embedder.calls
        assert not pending_stages(bound).stages
        if case == "other":
            assert not owner.remove("kept.txt", operation_id="discard").replayed
        assert not owner.drain_cleanup().pending
        assert owner.download(entry) == b"new chapter"
        assert b"new chapter" in owner.mirror_path(entry).read_bytes()
        assert not mirrors.retained_files(owner.mirror_root, entry)
        assert owner.verify().ok


def test_unfinished_standalone_write_keeps_its_source_and_path(tmp_path, monkeypatch):
    """A standalone serving stage cannot be cancelled when its inputs go away."""
    import palace.index

    from biblios import BoundShelf, pending_stages

    shelf, settings = make_shelf(tmp_path)
    with shelf:
        shelf.mkdir("parent")
        shelf.mkdir("elsewhere")
        entry = shelf.add("parent/file.txt", b"current").entry_id

        def fail(**kwargs):
            raise palace.index.IndexError("storage interrupted")

        with monkeypatch.context() as fault:
            fault.setattr(palace.index, "commit_plan", fail)
            result = shelf.reconcile(settings, embedder=HashEmbedder())
            assert result.outcome(entry).code == "publication-failed"

    with open_shelf(shelf.root) as owner:
        bound = BoundShelf(owner.local_binding(), owner)
        (pending,) = pending_stages(bound).stages
        assert pending.serving
        peer = owner.add("other.txt", b"independent")
        owner.rename("other.txt", "sibling.txt")
        revision = owner.revision
        change = CurationRequest(identifier(), revision, ReplaceContent(entry, b"later"))
        with pytest.raises(ConsumerError, match="stage-pending"):
            bound.curate(change)
        with pytest.raises(ConsumerError, match="stage-pending"):
            owner.move("parent", "elsewhere/parent", operation_id="later")
        assert bound.operation(change.operation_id).state == "unknown"
        assert owner.revision == revision and owner.download(entry) == b"current"
        assert owner.download(peer.entry_id) == b"independent"
        embedder = HashEmbedder()
        report = owner.reconcile(settings, entry_ids=(entry,), embedder=embedder)
        assert report.outcome(entry).stage_sha256 == pending.stage_sha256 and not embedder.calls
        assert not bound.curate(change).replayed and bound.curate(change).replayed
        owner.move("parent", "elsewhere/parent", operation_id="later")
        assert (
            owner.download(entry) == b"later"
            and owner.path_of(entry) == "elsewhere/parent/file.txt"
        )


def _interrupt_input(directory, step):
    from pathlib import Path

    from biblios import representation, shelf
    from tests.support import write_settings

    def stop(source, *args):
        assert source.read_bytes() == b"interrupted input 1589"
        os._exit(79)

    root = Path(directory)
    with open_shelf(root / "shelf") as owner:
        if step == "detect":
            shelf.sniff_media_type = stop
            owner.add("notes.txt", b"interrupted input 1589", operation_id="first")
        else:
            representation._convert = stop
            owner.reconcile(write_settings(root / "config"), embedder=HashEmbedder())


def test_delete_removes_interrupted_input_copies(tmp_path):
    """Killing either writer bypasses the temporary directory's ordinary cleanup."""
    import subprocess
    import sys
    from pathlib import Path

    host = tmp_path / "host"
    host.mkdir()
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1]), TMPDIR=str(host))

    def interrupt(step):
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                "from tests.test_cleanup import _interrupt_input; import sys; "
                "_interrupt_input(*sys.argv[1:])",
                str(tmp_path),
                step,
            ],
            env=env,
            timeout=30,
        )
        assert result.returncode == 79, step

    shelf, _ = make_shelf(tmp_path)
    with shelf:
        revision = shelf.revision
        other = shelf.local_binding().scratch_root / "caller.txt"
        other.write_bytes(b"independent")
    interrupt("detect")
    data = b"interrupted input 1589"
    with open_shelf(shelf.root) as owner:
        assert owner.revision == revision and not list(owner.files())
        entry = owner.add("notes.txt", data, operation_id="first").entry_id
    interrupt("convert")
    with open_shelf(shelf.root) as owner:
        assert owner.download(entry) == data
        owner.remove("notes.txt", operation_id="discard")
        remaining = [
            file.relative_to(tmp_path)
            for file in tmp_path.rglob("*")
            if file.is_file() and data in file.read_bytes()
        ]
        assert not remaining, "input copy survived removal"
        assert other.read_bytes() == b"independent" and owner.revision == revision + 2


def _interrupt_remove(root, stop):
    from castle import namespace_excision

    def exit_now(*args, **kwargs):
        os._exit(77)

    def after(call):
        def interrupted(*args, **kwargs):
            call(*args, **kwargs)
            exit_now()

        return interrupted

    if stop == "before":
        # The released writer kept the public fingerprint only in the cleanup
        # intent. A new owner has to preserve it before clearing that intent.
        cleanup._reserve_removal = lambda *args: None
        cleanup.execute_cleanup = exit_now
    elif stop == "retired":
        namespace_excision._cas_transition = after(namespace_excision._cas_transition)
    elif stop == "cleanup":
        history.delete_path = after(history.delete_path)
    elif stop == "reply":
        cleanup._complete = after(cleanup._complete)
    with open_shelf(root) as shelf:
        shelf.remove("selected.txt", operation_id="one-request")


def test_directory_delete_survives_process_death(tmp_path):
    import subprocess
    import sys
    from pathlib import Path

    for stop in ("before", "retired", "cleanup", "reply"):
        shelf, settings = make_shelf(tmp_path / stop)
        secret = b"selective-disposal-unique"
        with shelf:
            removed = shelf.add("selected.txt", secret)
            kept = shelf.add("kept.txt", b"surviving lighthouse")
            shelf.reconcile(settings, embedder=HashEmbedder())
            revision = shelf.revision
        child = subprocess.run(
            [
                sys.executable,
                "-c",
                "from tests.test_cleanup import _interrupt_remove; import sys; "
                "_interrupt_remove(*sys.argv[1:])",
                str(shelf.root),
                stop,
            ],
            env=dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1])),
            timeout=30,
        )
        assert child.returncode == 77, f"missed interruption at {stop}"
        with open_shelf(shelf.root) as owner:
            assert owner.download(kept.entry_id) == b"surviving lighthouse"
            if stop == "before":
                assert owner.download(removed.entry_id) == secret and owner.revision == revision
                owner.rename("selected.txt", "moved.txt")
                other = owner.add("selected.txt", b"independent")
                current = owner.revision
                try:
                    owner.remove("selected.txt", operation_id="one-request")
                except ConsumerError as error:
                    assert error.code == "operation-conflict" and error.effect == "none"
                else:
                    raise AssertionError("unsubmitted removal deleted a replacement")
                assert owner.revision == current
                assert owner.download(other.entry_id) == b"independent"
                assert owner.download(removed.entry_id) == secret
                continue
            assert [e.entry_id for e in owner.files()] == [kept.entry_id]
            assert not any(
                secret in file.read_bytes() for file in shelf.root.rglob("*") if file.is_file()
            ), "managed payload survived recovery"
            owner.add("selected.txt", b"new independent file")
            replay = owner.remove("selected.txt", operation_id="one-request")
            assert replay.replayed and replay.revision_after == revision + 1, (
                "lost reply caused a second delete"
            )
            assert owner.download(owner.stat("selected.txt").entry_id) == b"new independent file"


def test_delete_serializes_retry_and_invalidates_open_listing(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    shelf, _ = make_shelf(tmp_path)
    with shelf, ThreadPoolExecutor(max_workers=2) as workers:
        shelf.mkdir("folder")
        shelf.add("folder/a.txt", b"first")
        shelf.add("folder/b.txt", b"second")
        listing = shelf.files()
        next(listing)
        resolved, release = Event(), Event()
        original = shelf._record

        def pause(path):
            entry = original(path)
            if not resolved.is_set():
                resolved.set()
                assert release.wait(10)
            return entry

        monkeypatch.setattr(shelf, "_record", pause)
        first = workers.submit(shelf.remove, "folder", operation_id="same")
        assert resolved.wait(10)
        retry = workers.submit(shelf.remove, "folder", operation_id="same")
        release.set()
        results = first.result(), retry.result()
        assert [item.replayed for item in results] == [False, True]
        assert results[0].revision_after == results[1].revision_after
        assert list(listing) == [], "a paused listing returned an excised child"


def test_delete_refuses_unsupported_index_durability_before_retirement(tmp_path, monkeypatch):
    """An index incapable of the required writes can be detected before retiring Castle."""
    import sqlite3

    shelf, settings = make_shelf(tmp_path)
    with shelf:
        target = shelf.add("note.txt", b"retain until commit")
        shelf.reconcile(settings, embedder=HashEmbedder())
        before = shelf.revision, (shelf.root / "shelf.json").read_bytes()
        connect = sqlite3.connect

        class NoFullSync(sqlite3.Connection):
            def execute(self, sql, *args):
                if sql == "PRAGMA fullfsync=ON":
                    sql = "PRAGMA fullfsync=OFF"
                return super().execute(sql, *args)

        def unsupported(database, *args, **kwargs):
            if database == shelf.chunks_db:
                kwargs["factory"] = NoFullSync
            return connect(database, *args, **kwargs)

        with monkeypatch.context() as fault:
            fault.setattr(sqlite3, "connect", unsupported)
            with pytest.raises(ConsumerError):
                shelf.remove("note.txt", operation_id="same")
    with open_shelf(shelf.root) as fresh:
        assert (fresh.revision, (fresh.root / "shelf.json").read_bytes()) == before, (
            "retired the namespace before checking index durability"
        )
        assert fresh.download(target.entry_id) == b"retain until commit"
        assert not fresh.remove("note.txt", operation_id="same").replayed


def test_delete_waits_for_the_compacted_index_directory(tmp_path, monkeypatch):
    """A durable logical receipt alone cannot acknowledge disposal of the old index."""
    shelf, settings = make_shelf(tmp_path)
    payload = b"unique retired projection"
    with shelf:
        shelf.add("note.txt", payload)
        kept = shelf.add("other.txt", b"independent source")
        shelf.reconcile(settings, embedder=HashEmbedder())
        revision = shelf.revision
        sync = history.sync_directory

        def fail(directory):
            if directory == shelf.chunks_db.parent:
                raise OSError("index sync failed")
            sync(directory)

        with monkeypatch.context() as fault:
            fault.setattr(history, "sync_directory", fail)
            try:
                shelf.remove("note.txt", operation_id="one")
            except ConsumerError as error:
                assert error.effect == "recovery-required"
            else:
                raise AssertionError("acknowledged disposal without syncing the index directory")
    with open_shelf(shelf.root) as owner:
        retry = owner.remove("note.txt", operation_id="one")
        assert retry.replayed and owner.revision == revision + 1
        assert owner.download(kept.entry_id) == b"independent source"
        assert not any(
            payload in file.read_bytes() for file in owner.root.rglob("*") if file.is_file()
        )


@pytest.mark.parametrize("binding", ["directory", "borrowed"])
def test_interrupted_first_removal_commit_restores_admission(tmp_path, monkeypatch, binding):
    """A failed first write can leave Castle requesting recovery without an excision."""
    import sqlite3

    from castle import namespace_store
    from castle.namespace_environment import LocalSession

    from biblios import BoundShelf

    fixture = consumer_fixture(tmp_path)
    try:
        bound = fixture.bound if binding == "borrowed" else fixture.reopen()
        root = bound.binding.root
        entry = bound.curate(fixture.request()).mutation.affected_entry_ids[0]
        revision = bound.view.revision
        manifest = (root / "shelf.json").read_bytes()
        key = identifier()
        if binding == "borrowed":
            request = bound.preview_excision(
                history.ExcisionRequest(
                    key, revision, history.ExcisionSelection(entry_ids=(entry,)), (), root / "next"
                )
            ).request
            action = bound.excise
        else:
            request = CurationRequest(key, revision, DeleteEntry(entry))
            action = bound.curate

        handle = bound._shelf._handle
        commit = namespace_store._commit
        failed = False

        def interrupt(db):
            nonlocal failed
            if not failed and db is handle.db and handle.operation_id == key:
                failed = True
                raise sqlite3.OperationalError("first removal commit failed")
            commit(db)

        with monkeypatch.context() as fault, pytest.raises(ConsumerError) as interrupted:
            fault.setattr(namespace_store, "_commit", interrupt)
            action(request)
        assert failed and interrupted.value.effect == "recovery-required"
    finally:
        fixture.close()

    if binding == "borrowed":
        session = LocalSession(root / "namespace", root / "castle", root / "namespace.lock")
        with pytest.raises(ConsumerError, match="excision-not-submitted") as rejected:
            history.recover_excision(fixture.binding, session, request)
        assert rejected.value.effect == "none"
    with open_shelf(root) as owner:
        fresh = BoundShelf(owner.local_binding(), owner)
        assert (root / "shelf.json").read_bytes() == manifest
        assert not (root / "cleanup.sqlite").exists()
        assert fresh.view.revision == revision and fresh.download(entry) == b"fixture body"
        assert fresh.operation(key).state == "unknown"
        retry = fresh.excise if binding == "borrowed" else fresh.curate
        result = retry(request)
        assert result.mutation.operation_id == key
        assert result.mutation.revision_after == revision + 1


def test_first_delete_rejection_preserves_format_and_request(tmp_path, monkeypatch):
    from castle.namespace import NamespaceError

    for explicit in (False, True):
        fixture = consumer_fixture(tmp_path / str(explicit))
        try:
            bound = fixture.reopen()
            root = bound.binding.root
            entry = bound.curate(fixture.request()).mutation.affected_entry_ids[0]
            revision = bound.view.revision
            op = identifier()
            manifest = (root / "shelf.json").read_bytes()
            if explicit:
                proposal = bound.preview_excision(
                    history.ExcisionRequest(
                        op,
                        revision,
                        history.ExcisionSelection((bound.resolve(entry).cas_id,), (entry,)),
                        (),
                        root / "next",
                    )
                )
                call, request = bound.excise, proposal.request
                target, name = history, "execute_namespace"
            else:
                call, request = bound.curate, CurationRequest(op, revision, DeleteEntry(entry))
                target, name = cleanup, "execute_cleanup"

            def reject(*args, **kwargs):
                raise NamespaceError("namespace-revision-conflict", effect="none")

            with monkeypatch.context() as fault:
                fault.setattr(target, name, reject)
                try:
                    call(request)
                except ConsumerError as error:
                    assert error.effect == "none"
                else:
                    raise AssertionError("rejected deletion reported success")
            assert (root / "shelf.json").read_bytes() == manifest, "rejection migrated shelf"
            assert not (root / "cleanup.sqlite").exists()
            assert bound.view.revision == revision and bound.download(entry) == b"fixture body"
            assert bound.operation(op).state == "unknown"
            result = call(request)
            assert (result.mutation.operation_id, result.mutation.revision_after) == (
                op,
                revision + 1,
            )
        finally:
            fixture.close()
