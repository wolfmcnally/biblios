"""User-owned mirrors: edits are kept, replacement is a new ingestion, corruption isolates."""

from __future__ import annotations

import hashlib
import threading
from pathlib import Path

import pytest

from biblios.control import ConsumerError
from biblios.curation import CopyIdentity, CurationRequest, DuplicateEntry, ReplaceContent
from biblios.mirrors import retained_files
from biblios.pipeline import ConsumerPipeline, DerivationPolicy
from biblios.testing import HashEmbedder, OverlapReranker
from tests.consumer_fixtures import LANE_POLICY_FIELDS, consumer_fixture, identifier, lane_pipeline
from tests.support import NOTES, TIDE, make_shelf

POLICY = DerivationPolicy(*LANE_POLICY_FIELDS)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _edited(body: str) -> str:
    return f"# Body\n\n{body}\n"


def _rendered(body: str) -> bytes:
    """The fixture renderer's output for converted ``body``: content only, no name."""
    return f"# Body\n\n{body}\n\n## Extra\n\nIndependent body row.\n".encode()


def _pipeline(fixture, calls: list) -> ConsumerPipeline:
    return lane_pipeline(fixture, calls)


def _hits(fixture, query: str) -> set[str]:
    found = fixture.bound.search(query, embedder=HashEmbedder(), reranker=OverlapReranker())
    return {hit.entry_id for hit in found.hits}


def _outcome(result, entry: str) -> tuple[str, str | None]:
    item = result.outcome(entry)
    return item.outcome, item.code


@pytest.fixture
def seeded(tmp_path: Path):
    fixture = consumer_fixture(tmp_path)
    try:
        calls: list = []
        pipeline = _pipeline(fixture, calls)
        entry = fixture.bound.curate(
            fixture.request(data=b"Lighthouse lens maintenance.")
        ).mutation.affected_entry_ids[0]
        result = fixture.bound.derive(pipeline, entry, operation_id=identifier())
        assert _outcome(result, entry) == ("searchable", None)
        yield fixture, pipeline, entry, calls
    finally:
        fixture.close()


def _replace(fixture, entry: str, data: bytes) -> None:
    fixture.bound.curate(
        CurationRequest(identifier(), fixture.bound.view.revision, ReplaceContent(entry, data))
    )


def _second(fixture, pipeline) -> str:
    other = fixture.bound.curate(
        fixture.request("tide.txt", b"Harbour tide tables.")
    ).mutation.affected_entry_ids[0]
    fixture.bound.derive(pipeline, other, operation_id=identifier())
    return other


def test_replacement_is_a_new_ingestion_that_keeps_an_unindexed_edit(seeded) -> None:
    """Failure mode: replacing a file overwrites, deletes or moves the user's mirror when
    it holds a direct edit not yet re-indexed, converts over it, or keeps the old mirror
    searchable (plan F034: the edit stays in place, reported, and nothing converts)."""
    fixture, pipeline, entry, calls = seeded
    path = fixture.bound._shelf.mirror_path(entry)
    edit = _edited("Lighthouse lens maintenance, corrected by hand.").encode()
    path.write_bytes(edit)
    inode = path.stat().st_ino
    _replace(fixture, entry, b"Harbour tide tables.")
    before = len(calls)
    result = fixture.bound.derive(pipeline, entry, operation_id=identifier())
    assert _outcome(result, entry) == ("pending", "replaced-mirror-edited")
    assert path.read_bytes() == edit and path.stat().st_ino == inode
    assert retained_files(fixture.binding.mirror_root, entry) == []
    assert len(calls) == before, "a conversion ran over the user's edit"
    assert entry not in _hits(fixture, "Harbour tide tables")
    found = fixture.bound.search(
        "corrected by hand", embedder=HashEmbedder(), reranker=OverlapReranker()
    )
    assert all("corrected" not in hit.chunk for hit in found.hits)


def test_an_edit_during_a_replacement_window_is_kept(seeded) -> None:
    """Failure mode: an edit made while the new conversion embeds is overwritten; the
    exchange displaces only the bytes it expected and swaps back otherwise."""
    fixture, pipeline, entry, _calls = seeded
    path = fixture.bound._shelf.mirror_path(entry)
    _replace(fixture, entry, b"Harbour tide tables.")
    entered, release = threading.Event(), threading.Event()
    edit = _edited("Edited while the provider was working.").encode()

    class Held(HashEmbedder):
        def embed(self, texts):
            entered.set()
            assert release.wait(10)
            return super().embed(texts)

    pipeline.embedder = Held()
    results: list = []
    worker = threading.Thread(
        target=lambda: results.append(
            fixture.bound.derive(pipeline, entry, operation_id=identifier())
        )
    )
    worker.start()
    try:
        assert entered.wait(10)
        path.write_bytes(edit)
    finally:
        release.set()
        worker.join(15)
    assert _outcome(results[0], entry)[1] == "mirror-changed-concurrently"
    assert path.read_bytes() == edit
    assert all(file.read_bytes() != edit for file in retained_files(path.parent, entry))


def test_a_corrupt_mirror_isolates_only_its_entry(seeded) -> None:
    """Failure mode: one unreadable mirror blocks the shelf or another entry's search."""
    fixture, pipeline, entry, _calls = seeded
    other = _second(fixture, pipeline)
    broken = b"\xff\xfe not unicode"
    fixture.bound._shelf.mirror_path(entry).write_bytes(broken)
    result = fixture.bound.derive(pipeline, entry, operation_id=identifier())
    assert _outcome(result, entry) == ("isolated:mirror-unicode-invalid", None)
    assert _hits(fixture, "Harbour tide tables") == {other}
    with pytest.raises(Exception, match="mirror-unicode-invalid"):
        fixture.bound.read(entry)
    assert fixture.bound._shelf.mirror_path(entry).read_bytes() == broken


def test_an_update_is_validated_at_its_seam_and_keeps_the_previous_mirror(seeded) -> None:
    """Failure mode: a malformed update lands, a stale update overwrites a newer edit,
    or a valid update discards the bytes it replaced."""
    from dataclasses import replace

    fixture, pipeline, entry, _calls = seeded
    path = fixture.bound._shelf.mirror_path(entry)
    original = path.read_bytes()
    policy = pipeline.policy
    pipeline.policy = replace(policy, max_mirror_bytes=len(original))
    invalid = fixture.bound.update_mirror(
        pipeline,
        entry,
        operation_id=identifier(),
        markdown=_edited("x" * len(original)),
        expected_sha256=_sha(original),
    )
    pipeline.policy = policy
    assert _outcome(invalid, entry)[1] == "mirror-update-invalid:mirror-too-large"
    stale = fixture.bound.update_mirror(
        pipeline,
        entry,
        operation_id=identifier(),
        markdown=_edited("Stale."),
        expected_sha256=_sha(b"something else"),
    )
    assert _outcome(stale, entry)[0] != "searchable"
    assert path.read_bytes() == original and not retained_files(path.parent, entry)

    text = _edited("Speaker names corrected in the harbour log.")
    done = fixture.bound.update_mirror(
        pipeline, entry, operation_id=identifier(), markdown=text, expected_sha256=_sha(original)
    )
    assert _outcome(done, entry) == ("searchable", None) and path.read_text() == text
    assert [file.read_bytes() for file in retained_files(path.parent, entry)] == [original]
    assert entry in _hits(fixture, "Speaker names corrected")


def test_a_copy_gets_one_first_mirror_from_its_own_grant(seeded) -> None:
    """Failure mode: a copy never becomes searchable, its grant recreates a mirror the
    user deleted, or a copy with no recorded grant is materialized from Castle alone."""
    import sqlite3

    from biblios.derived import VOLATILE_NAME

    fixture, pipeline, entry, _calls = seeded
    copies = [identifier(), identifier()]
    for copy_id, name in zip(copies, ("copy.txt", "other.txt"), strict=True):
        fixture.bound.curate(
            CurationRequest(
                identifier(),
                fixture.bound.view.revision,
                DuplicateEntry(entry, fixture.root_id, name, (CopyIdentity(entry, copy_id),)),
            )
        )
    first, second = copies
    conn = sqlite3.connect(fixture.binding.palace_root / VOLATILE_NAME, isolation_level=None)
    conn.execute("DELETE FROM grants WHERE entry_id=?", (second,))
    conn.close()
    granted = fixture.bound.derive(pipeline, first, operation_id=identifier())
    path = fixture.bound._shelf.mirror_path(first)
    assert _outcome(granted, first) == ("searchable", None) and path.is_file()
    path.unlink()
    spent = fixture.bound.derive(pipeline, first, operation_id=identifier())
    assert _outcome(spent, first) == ("isolated:mirror-missing", None) and not path.exists()
    ungranted = fixture.bound.derive(pipeline, second, operation_id=identifier())
    assert _outcome(ungranted, second) == ("unrecorded", "creation-grant-required")
    assert not fixture.bound._shelf.mirror_path(second).exists()


def test_a_direct_edit_is_reindexed_only_when_named_without_conversion(seeded) -> None:
    """Failure mode: re-indexing an edited mirror re-converts the source, or keeps
    serving the text the user replaced."""
    fixture, pipeline, entry, calls = seeded
    path = fixture.bound._shelf.mirror_path(entry)
    edit = _rendered("Speaker two: the keeper trims the wick.")
    path.write_bytes(edit)
    converted = len(calls)
    result = fixture.bound.derive(pipeline, entry, operation_id=identifier())
    assert _outcome(result, entry) == ("searchable", None) and len(calls) == converted
    assert path.read_bytes() == edit and not retained_files(path.parent, entry)
    assert entry in _hits(fixture, "keeper trims the wick")
    stale = fixture.bound.search(
        "Lighthouse lens maintenance", embedder=HashEmbedder(), reranker=OverlapReranker()
    )
    assert all("Lighthouse lens maintenance" not in hit.chunk for hit in stale.hits)


def test_an_update_serves_the_prior_mirror_until_publication_and_replays(seeded) -> None:
    """Failure mode: an update is visible before its index commit, or a replay embeds
    again."""
    fixture, pipeline, entry, _calls = seeded
    path = fixture.bound._shelf.mirror_path(entry)
    original = path.read_bytes()
    entered, release = threading.Event(), threading.Event()

    class Held(HashEmbedder):
        def embed(self, texts):
            self.calls.append(tuple(texts))
            entered.set()
            assert release.wait(10)
            return HashEmbedder.embed(self, texts)

    held = Held()
    pipeline.embedder = held
    operation = identifier()
    text = _edited("Speaker names corrected.")
    results: list = []

    def run() -> None:
        results.append(
            fixture.bound.update_mirror(
                pipeline,
                entry,
                operation_id=operation,
                markdown=text,
                expected_sha256=_sha(original),
            )
        )

    worker = threading.Thread(target=run)
    worker.start()
    try:
        assert entered.wait(10)
        assert path.read_bytes() == original, "the update was written before publication"
        assert fixture.bound.read(entry).text == original.decode()
    finally:
        release.set()
        worker.join(15)
    assert _outcome(results[0], entry) == ("searchable", None) and path.read_text() == text
    embedded = len(held.calls)
    replay = fixture.bound.update_mirror(
        pipeline, entry, operation_id=operation, markdown=text, expected_sha256=_sha(original)
    )
    assert replay.replayed and len(held.calls) == embedded, "replay embedded again"


@pytest.mark.parametrize("start", ["before", "after"])
def test_a_mirror_read_cannot_cross_an_unaccepted_exchange(seeded, monkeypatch, start):
    """Pause either side of the reader's first record lookup, before the index commit."""
    from concurrent.futures import ThreadPoolExecutor

    import palace.index

    from biblios import core, mirrors
    from biblios.search import MirrorUnavailable

    fixture, pipeline, entry, _ = seeded
    kept = _second(fixture, pipeline)
    bound = fixture.bound
    old = bound.read(entry).text
    new = _edited("A revision still being served.")
    ready, reading, swapped, finish = (threading.Event() for _ in range(4))
    original, commit, read = core._Run._served_seq, palace.index.commit_plan, mirrors.read_mirror

    def before_exchange(self, entry_id, *, odd):
        if odd and start == "before":
            ready.set()
            assert reading.wait(20)
        return original(self, entry_id, odd=odd)

    def before_commit(**kwargs):
        swapped.set()
        assert finish.wait(20)
        return commit(**kwargs)

    def interleave(path, root):
        if start == "before" and threading.current_thread() is threading.main_thread():
            reading.set()
            assert swapped.wait(20)
        return read(path, root)

    monkeypatch.setattr(core._Run, "_served_seq", before_exchange)
    monkeypatch.setattr(palace.index, "commit_plan", before_commit)
    monkeypatch.setattr(mirrors, "read_mirror", interleave)
    with ThreadPoolExecutor(max_workers=1) as pool:
        task = pool.submit(
            bound.update_mirror,
            pipeline,
            entry,
            operation_id=identifier(),
            markdown=new,
            expected_sha256=_sha(old.encode()),
        )
        try:
            assert (ready if start == "before" else swapped).wait(20)
            try:
                bound.read(entry)
            except ConsumerError as error:
                assert error.code in ("commit-in-flight", "commit-during-read")
            else:
                raise AssertionError("read returned unaccepted mirror text")
            with pytest.raises(MirrorUnavailable, match="commit-in-flight"):
                bound._shelf.read(entry)
            assert "tide tables" in bound.read(kept).text
            assert _hits(fixture, "Harbour tide tables") == {kept}
        finally:
            finish.set()
        assert task.result().outcome(entry).outcome == "searchable"
    assert bound.read(entry).text == new


@pytest.mark.parametrize(
    "window", ["exchange", "before", "after", "cleanup", "refusal", "accepted", "superseded"]
)
def test_an_interrupted_update_publishes_once_and_preserves_later_edits(
    seeded, monkeypatch, window
):
    import palace.index

    from biblios import core, mirrors, pending_stages

    class Interrupted(BaseException):
        pass

    fixture, pipeline, entry, _ = seeded
    bound = fixture.bound
    path = bound._shelf.mirror_path(entry)
    old = path.read_bytes()
    new = _edited("Changed lighting schedule.")
    arguments = dict(operation_id=identifier(), markdown=new, expected_sha256=_sha(old))
    bound.enable_vector_feed()
    rename, commit, accept = mirrors._rename, palace.index.commit_plan, core._Run._accept
    committed, accepted = [], []

    def exchange(source, target, flag):
        rename(source, target, flag)
        if window == "exchange" and flag == "swap":
            raise Interrupted

    def publish(**kwargs):
        if window == "before":
            raise Interrupted
        committed.append(commit(**kwargs))
        if window == "after":
            raise Interrupted

    def finish(self, prepared, stage, rows):
        accept(self, prepared, stage, rows)
        accepted.append(stage.stage_sha256)
        raise Interrupted

    def interrupt_cleanup(*args):
        if window == "refusal":
            raise OSError("staging cleanup failed")
        raise Interrupted

    with monkeypatch.context() as fault:
        fault.setattr(mirrors, "_rename", exchange)
        fault.setattr(palace.index, "commit_plan", publish)
        if window in ("cleanup", "refusal"):
            fault.setattr(core, "_drop_stage", interrupt_cleanup)
        else:
            fault.setattr(core._Run, "_accept", finish)
        if window == "refusal":
            original = bound.update_mirror(pipeline, entry, **arguments)
            assert original.accepted, "cleanup refusal concealed the committed update"
            assert original.outcome(entry).code == "stage-cleanup-required"
            accepted.append(original.accepted[0].stage_sha256)
        else:
            with pytest.raises(Interrupted):
                bound.update_mirror(pipeline, entry, **arguments)
    owner = fixture.reopen()
    if window == "superseded":
        changed = owner.update_mirror(
            pipeline,
            entry,
            operation_id=identifier(),
            markdown=old.decode(),
            expected_sha256=_sha(new.encode()),
        )
        assert changed.outcome(entry).outcome == "searchable"
    tip, calls = owner.vector_status().last_seq, len(pipeline.embedder.calls)

    def observe(**kwargs):
        committed.append(commit(**kwargs))

    with monkeypatch.context() as monitor:
        monitor.setattr(palace.index, "commit_plan", observe)
        answer = owner.update_mirror(pipeline, entry, **arguments)
    outcome = answer.outcome(entry)
    assert outcome.outcome == "searchable"
    assert path.read_bytes() == (old if window == "superseded" else new.encode()), (
        "retry replaced a subsequent edit"
    )
    assert len(committed) == 1, "recovery committed the index twice"
    assert len(pipeline.embedder.calls) == calls
    if tip:
        assert owner.vector_status().last_seq == tip
    if accepted:
        assert outcome.stage_sha256 == accepted[0] and answer.replayed
    assert not pending_stages(owner).stages, "accepted stage still blocks later removal"
    assert not path.with_suffix(".partial").exists(), "the displaced version was stranded"
    assert old in {f.read_bytes() for f in retained_files(path.parent, entry)}
    assert owner.update_mirror(pipeline, entry, **arguments).replayed


@pytest.mark.parametrize("window", ["before-exchange", "after-commit"])
def test_a_direct_edit_survives_the_interrupted_publication(seeded, monkeypatch, window):
    """The displaced edit must go back. A later edit must never be exchanged again."""
    import palace.index

    from biblios import mirrors

    fixture, pipeline, entry, _ = seeded
    bound = fixture.bound
    path = bound._shelf.mirror_path(entry)
    edit = _edited("Edited by hand between saves.")
    arguments = dict(
        operation_id=identifier(),
        markdown=_edited("Proposed schedule."),
        expected_sha256=_sha(path.read_bytes()),
    )
    bound.enable_vector_feed()
    rename, commit = mirrors._rename, palace.index.commit_plan

    def exchange(source, target, flag):
        if flag == "swap" and window == "before-exchange":
            path.write_text(edit)
            rename(source, target, flag)
            raise KeyboardInterrupt
        rename(source, target, flag)

    def publish(**kwargs):
        commit(**kwargs)
        if window == "after-commit":
            path.write_text(edit)
            raise KeyboardInterrupt

    with monkeypatch.context() as fault:
        fault.setattr(mirrors, "_rename", exchange)
        fault.setattr(palace.index, "commit_plan", publish)
        with pytest.raises(KeyboardInterrupt):
            bound.update_mirror(pipeline, entry, **arguments)
    owner = fixture.reopen()
    tip, calls = owner.vector_status().last_seq, len(pipeline.embedder.calls)
    answer = owner.update_mirror(pipeline, entry, **arguments)
    assert path.read_text() == edit, "recovery displaced the intervening edit"
    assert owner.vector_status().last_seq == tip and len(pipeline.embedder.calls) == calls
    if window == "before-exchange":
        assert answer.outcome(entry).code == "mirror-changed-concurrently" and not answer.accepted
    else:
        assert answer.accepted, "recovery retried the exchange after the index committed"
        assert (
            owner.read(entry).text == edit and owner.read(entry).mirror_state == "pending-reindex"
        )
        assert owner.derive(pipeline, entry, operation_id=identifier()).accepted
        assert owner.read(entry).mirror_state == "searchable"


def test_a_resumed_acceptance_survives_both_lost_replies(seeded, monkeypatch):
    """The originating edit and its explicit resumer each have one operation ID."""
    from biblios import core, pending_stages, resume_stages
    from tests.test_core import _Holding

    fixture, pipeline, entry, _ = seeded
    bound = fixture.bound
    path = bound._shelf.mirror_path(entry)
    holding = _Holding()
    holding.release = True
    edit = dict(
        operation_id=identifier(),
        markdown=_edited("Adjusted schedule."),
        expected_sha256=_sha(path.read_bytes()),
        authority=holding,
    )
    resume = dict(
        operation_id=identifier(), entry_ids=(entry,), pipeline=pipeline, authority=holding
    )
    accept = core._Run._accept

    def stop(*args):
        raise KeyboardInterrupt

    def lost(*args):
        accept(*args)
        raise KeyboardInterrupt

    with monkeypatch.context() as fault:
        fault.setattr(core._Run, "_accept", stop)
        with pytest.raises(KeyboardInterrupt):
            bound.update_mirror(pipeline, entry, **edit)
        [stage] = pending_stages(bound).stages
        calls = len(pipeline.embedder.calls)
        fault.setattr(core._Run, "_accept", lost)
        with pytest.raises(KeyboardInterrupt):
            resume_stages(fixture.reopen(), **resume)
    owner = fixture.reopen()
    initial = owner.update_mirror(pipeline, entry, **edit)
    assert initial.replayed and initial.accepted[0].stage_sha256 == stage.stage_sha256
    assert initial.provider_calls == 1 and initial.outcome(entry).embedded > 0, (
        "resumption lost the original provider work"
    )
    assert pending_stages(owner).stages, "replay consumed the caller's outstanding acknowledgment"
    holding.head.add(stage.stage_sha256)
    done = resume_stages(owner, identifier(), (entry,), pipeline=pipeline, authority=holding)
    assert not pending_stages(owner).stages and not done.accepted
    replay = resume_stages(fixture.reopen(), **resume)
    assert replay.replayed and replay.accepted == initial.accepted, (
        "acknowledgment erased the resumer's committed outcome"
    )
    assert replay.provider_calls == 0 and len(pipeline.embedder.calls) == calls
    assert len(holding.promoted) == 1


def test_an_interrupted_batch_keeps_only_its_committed_surviving_results(tmp_path, monkeypatch):
    """A later deletion redacts the partial receipt without repeating either earlier publication."""
    from biblios import core, open_shelf

    class Interrupted(BaseException):
        pass

    owner, settings = make_shelf(tmp_path)
    key = identifier()
    model = HashEmbedder()
    finish = core._Run._accept
    accepted = []

    def stop(self, prepared, stage, rows):
        finish(self, prepared, stage, rows)
        accepted.append(self.outcomes[-1])
        if len(accepted) == 2:
            raise Interrupted

    with owner:
        targets = tuple(
            owner.add(f"note{n}.txt", f"Index note number {n}".encode()).entry_id for n in range(3)
        )
        request = dict(operation_id=key, entry_ids=targets, embedder=model)
        with monkeypatch.context() as fault:
            fault.setattr(core._Run, "_accept", stop)
            with pytest.raises(Interrupted):
                owner.reconcile(settings, **request)
    removed, kept = accepted
    with open_shelf(owner.root) as recovered:
        name = recovered.resolve(removed.entry_id).path
        payload = recovered.download(removed.entry_id)
        recovered.remove(name)
    with open_shelf(owner.root) as fresh:
        calls = len(model.calls)
        reply = fresh.reconcile(settings, **request)
        assert reply.replayed and reply.yielded and reply.redacted, (
            "lost the accepted prefix of an interrupted batch"
        )
        assert reply.entries == (kept,) and len(model.calls) == calls
        assert [item.stage_sha256 for item in reply.accepted] == [kept.stage_sha256]
        for file in fresh.root.rglob("*"):
            if file.is_file():
                data = file.read_bytes()
                assert payload not in data and name.encode() not in data
                # Castle reserves retired entry IDs against reuse.
                if file != fresh.root / "namespace" / "namespace.sqlite":
                    assert removed.entry_id.encode() not in data, (
                        "partial receipt retained an excised identifier"
                    )
        again = fresh.reconcile(settings, **request)
        assert again == reply
        with pytest.raises(ConsumerError, match="operation-conflict"):
            fresh.reconcile(settings, embedder=model, entry_ids=(kept.entry_id,), operation_id=key)


def test_an_index_write_must_be_read_back_before_acceptance(seeded, monkeypatch):
    """A nominally successful write with the previous rows still present is not accepted."""
    import palace.index

    fixture, pipeline, entry, _ = seeded
    bound = fixture.bound
    old = bound.read(entry).text
    new = _edited("Tidal generator repair.")
    with monkeypatch.context() as fault:
        fault.setattr(palace.index, "commit_plan", lambda **kwargs: None)
        answer = bound.update_mirror(
            pipeline,
            entry,
            operation_id=identifier(),
            markdown=new,
            expected_sha256=_sha(old.encode()),
        )
    assert answer.outcome(entry).outcome == "recovery-required" and not answer.accepted, (
        "accepted rows absent from the committed index"
    )
    again = fixture.reopen()
    before = len(pipeline.embedder.calls)
    assert (
        again.derive(pipeline, entry, operation_id=identifier()).outcome(entry).outcome
        == "searchable"
    )
    assert len(pipeline.embedder.calls) == before
    assert again.read(entry).text == new
    assert _hits(fixture, "Tidal generator repair") == {entry}


def test_a_visible_first_mirror_is_not_proof_of_a_directory_flush(seeded, monkeypatch):
    import os

    from biblios import control

    fixture, pipeline, _, calls = seeded
    bound = fixture.bound
    entry = bound.curate(
        fixture.request("fresh.txt", b"First version.")
    ).mutation.affected_entry_ids[0]
    path = bound._shelf.mirror_path(entry)
    sync = control.sync_descriptor

    def fail(fd):
        if path.is_file() and os.path.samestat(path.parent.stat(), os.fstat(fd)):
            raise OSError("unconfirmed mirror name")
        sync(fd)

    with monkeypatch.context() as fault:
        fault.setattr(control, "sync_descriptor", fail)
        first = bound.derive(pipeline, entry, operation_id=identifier())
        assert path.is_file() and not first.accepted
        before = len(calls), len(pipeline.embedder.calls)
        retry = fixture.reopen().derive(pipeline, entry, operation_id=identifier())
        assert not retry.accepted, "accepted the first mirror with no durable name"
        assert (len(calls), len(pipeline.embedder.calls)) == before
    owner = fixture.reopen()
    assert owner.derive(pipeline, entry, operation_id=identifier()).accepted
    assert "First version." in owner.read(entry).text
    assert len(calls) == before[0]


def test_an_unrecordable_edit_never_reaches_the_provider(seeded, monkeypatch):
    """Refusing the pre-send record preserves the visible file and the old index."""
    from biblios.derived import DerivedStore

    fixture, pipeline, entry, _ = seeded
    bound = fixture.bound
    bound.enable_vector_feed()
    tip = bound.vector_status().last_seq
    old = bound._shelf.mirror_path(entry).read_bytes()
    args = dict(
        operation_id=identifier(), markdown=_edited("New lamp power."), expected_sha256=_sha(old)
    )
    calls = len(pipeline.embedder.calls)
    initialize = DerivedStore.__init__

    def refuse(store, *args, **kwargs):
        initialize(store, *args, **kwargs)
        if not store.read_only:
            store.conn.execute(
                "CREATE TEMP TRIGGER deny_step BEFORE INSERT ON operation_entries "
                "BEGIN SELECT RAISE(ABORT, 'cannot record this dispatch'); END"
            )

    with monkeypatch.context() as fault:
        fault.setattr(DerivedStore, "__init__", refuse)
        reply = bound.update_mirror(pipeline, entry, **args)
    assert len(pipeline.embedder.calls) == calls, "sent the edit before recording dispatch"
    assert _outcome(reply, entry) == ("pending", "dispatch-checkpoint-failed")
    owner = fixture.reopen()
    assert owner.update_mirror(pipeline, entry, **args).replayed
    assert owner.vector_status().last_seq == tip
    assert owner.read(entry).text.encode() == old
    assert len(pipeline.embedder.calls) == calls
    args["operation_id"] = identifier()
    assert owner.update_mirror(pipeline, entry, **args).accepted
    assert len(pipeline.embedder.calls) == calls + 1


def test_a_lost_acceptance_commit_reply_uses_the_saved_outcome(seeded, monkeypatch):
    import json
    import sqlite3
    from contextlib import contextmanager

    from biblios import core, pending_stages

    fixture, pipeline, entry, _ = seeded
    bound = fixture.bound
    key = identifier()
    arguments = dict(
        operation_id=key,
        markdown=_edited("Revised schedule."),
        expected_sha256=_sha(bound._shelf.mirror_path(entry).read_bytes()),
    )
    transaction = core.transaction
    interrupted = []

    @contextmanager
    def lose_reply(conn):
        with transaction(conn):
            yield conn
        if (
            not interrupted
            and conn.execute(
                "SELECT 1 FROM sqlite_master WHERE name='operation_entries'"
            ).fetchone()
            and any(
                json.loads(document)["accepted"]
                for (document,) in conn.execute(
                    "SELECT result FROM operation_entries WHERE operation_id=?", (key,)
                )
            )
        ):
            interrupted.append(True)
            raise sqlite3.OperationalError("lost acknowledgment")

    with monkeypatch.context() as fault:
        fault.setattr(core, "transaction", lose_reply)
        answer = bound.update_mirror(pipeline, entry, **arguments)
    assert interrupted and answer.accepted, "lost reply hid a durable acceptance"
    owner = fixture.reopen()
    replay = owner.update_mirror(pipeline, entry, **arguments)
    assert replay.replayed and replay.accepted == answer.accepted
    assert not pending_stages(owner).stages and owner.read(entry).text == arguments["markdown"]


def test_mirror_recovery_retries_directory_flushes_before_acceptance(seeded, monkeypatch):
    import os

    from biblios import control
    from biblios.mirrors import retention_directory

    fixture, pipeline, entry, _ = seeded
    current = fixture.bound
    path = current._shelf.mirror_path(entry)
    records = retention_directory(fixture.binding.palace_root, entry)
    sync = control.sync_descriptor
    partial = path.with_suffix(".partial")

    def fail(fd):
        if directory.is_dir() and os.path.samestat(directory.stat(), os.fstat(fd)):
            if not after_move or not partial.exists():
                raise OSError("unsynced mirror publication")
        sync(fd)

    # Retention records precede the move. Also interrupt the last directory
    # flush when no partial remains to force a second retention attempt.
    for directory, after_move in (
        (path.parent, False),
        (records, False),
        (records.parent, False),
        (path.parent, True),
    ):
        old = path.read_bytes()
        new = _edited(f"Replacing the {directory.name} copy after_move={after_move}.")
        with monkeypatch.context() as fault:
            fault.setattr(control, "sync_descriptor", fail)
            first = current.update_mirror(
                pipeline, entry, operation_id=identifier(), markdown=new, expected_sha256=_sha(old)
            )
            assert first.outcome(entry).outcome == "recovery-required", (
                "acknowledged a mirror without a directory flush"
            )
            assert partial.exists() != after_move
            current = fixture.reopen()
            calls = len(pipeline.embedder.calls)
            retry = current.derive(pipeline, entry, operation_id=identifier())
            assert retry.outcome(entry).outcome == "recovery-required", (
                "accepted an unflushed mirror on retry"
            )
        current = fixture.reopen()
        final = current.derive(pipeline, entry, operation_id=identifier())
        assert final.outcome(entry).outcome == "searchable"
        assert len(pipeline.embedder.calls) == calls
        assert current.read(entry).text == new
        assert old in {f.read_bytes() for f in retained_files(path.parent, entry)}


def test_an_edit_racing_a_failed_update_is_kept(seeded, monkeypatch) -> None:
    """Failure mode: a failed update, or its later resumption, overwrites an edit made
    after the exchange, or loses the bytes the exchange displaced."""
    import palace.index

    fixture, pipeline, entry, _calls = seeded
    path = fixture.bound._shelf.mirror_path(entry)
    original = path.read_bytes()
    late = _edited("A later edit by hand.").encode()

    def failing_commit(**kwargs):
        path.write_bytes(late)
        raise palace.index.IndexError("palace refused")

    monkeypatch.setattr(palace.index, "commit_plan", failing_commit)
    failed = fixture.bound.update_mirror(
        pipeline,
        entry,
        operation_id=identifier(),
        markdown=_edited("Update."),
        expected_sha256=_sha(original),
    )
    assert _outcome(failed, entry) == ("recovery-required", "publication-failed")
    assert path.read_bytes() == late
    assert original in {file.read_bytes() for file in retained_files(path.parent, entry)}
    monkeypatch.undo()
    fixture.bound.derive(pipeline, entry, operation_id=identifier())
    assert path.read_bytes() == late, "resuming the update overwrote a later edit"


def test_policy_refusals_of_an_edit_isolate_only_that_entry(seeded) -> None:
    """Failure mode: an edit refused by the declared policy blocks the shelf, or a header
    that is not YAML isolates the entry (a header is never an authority, so it can only
    contribute searchable metadata, never refuse the content)."""
    from dataclasses import replace

    fixture, pipeline, entry, _calls = seeded
    other = _second(fixture, pipeline)
    path = fixture.bound._shelf.mirror_path(entry)
    pipeline.policy = replace(pipeline.policy, max_mirror_bytes=len(path.read_bytes()) + 16)
    path.write_bytes(_rendered("x" * 64))
    large = fixture.bound.derive(pipeline, entry, operation_id=identifier())
    assert "mirror-too-large" in str(_outcome(large, entry))
    assert _hits(fixture, "Harbour tide tables") == {other}
    pipeline.policy = POLICY
    path.write_bytes(b"---\nspeakers: [\n---\n" + _rendered("Edited lighthouse ledger."))
    header = fixture.bound.derive(pipeline, entry, operation_id=identifier())
    assert _outcome(header, entry) == ("searchable", None)
    assert entry in _hits(fixture, "Edited lighthouse ledger")


def test_a_symlinked_mirror_isolates_without_being_followed(seeded, tmp_path: Path) -> None:
    """Failure mode: Biblios follows a symlink at a mirror path, or it blocks the shelf."""
    fixture, pipeline, entry, _calls = seeded
    other = _second(fixture, pipeline)
    outside = tmp_path / "outside.md"
    outside.write_bytes(_rendered("Outside the shelf."))
    path = fixture.bound._shelf.mirror_path(entry)
    path.unlink()
    path.symlink_to(outside)
    result = fixture.bound.derive(pipeline, entry, operation_id=identifier())
    assert "mirror-path-unsafe" in str(_outcome(result, entry))
    assert _hits(fixture, "Harbour tide tables") == {other}
    assert path.is_symlink() and outside.read_bytes() == _rendered("Outside the shelf.")


def test_isolation_survives_reopen_and_refuses_seal(tmp_path: Path) -> None:
    """Failure mode: reopening forgets an isolated entry, or a shelf seals with a mirror
    Biblios cannot index."""
    from biblios import open_shelf
    from biblios.errors import BibliosError
    from biblios.progress import diagnose

    shelf, settings = make_shelf(tmp_path)
    with shelf:
        notes = shelf.add("notes.txt", NOTES.encode(), media_type="text/plain")
        shelf.add("tide.txt", TIDE.encode(), media_type="text/plain")
        shelf.reconcile(settings, embedder=HashEmbedder())
        shelf.mirror_path(notes.entry_id).write_bytes(b"\xff not unicode")
        report = shelf.reconcile(settings, embedder=HashEmbedder(), entry_ids=[notes.entry_id])
        assert report.outcome(notes.entry_id).outcome == "isolated:mirror-unicode-invalid"
        with pytest.raises(BibliosError, match="mirror-states-unsettled"):
            shelf.seal()
        assert not shelf.sealed
    with open_shelf(shelf.root) as reopened:
        assert diagnose(reopened)[0].isolated == 1, "isolation lost across reopen"


def test_an_isolated_mirror_is_never_a_stack_hit(tmp_path: Path) -> None:
    """Failure mode: an isolated entry answers in a stack search."""
    from biblios.consumer import open_bound_stack

    fixtures = [consumer_fixture(tmp_path / name) for name in ("a", "b")]
    try:
        ids = []
        for fixture in fixtures:
            pipeline = _pipeline(fixture, [])
            entry = fixture.bound.curate(
                fixture.request(data=b"Lighthouse lens maintenance.")
            ).mutation.affected_entry_ids[0]
            fixture.bound.derive(pipeline, entry, operation_id=identifier())
            ids.append(entry)
        fixtures[0].bound._shelf.mirror_path(ids[0]).write_bytes(b"\xff not unicode")
        stack = open_bound_stack(tuple(fixture.bound for fixture in fixtures))
        found = stack.search("Lighthouse lens", embedder=HashEmbedder(), reranker=OverlapReranker())
        assert {hit.entry_id for hit in found.hits} == {ids[1]}
    finally:
        for fixture in fixtures:
            fixture.close()


def test_an_update_interrupted_after_its_vectors_resumes_without_embedding(
    seeded, monkeypatch
) -> None:
    """Failure mode: an update interrupted after its vectors were persisted embeds again
    when the entry is next brought current, or publishes nothing."""
    import palace.index

    fixture, pipeline, entry, _calls = seeded
    path = fixture.bound._shelf.mirror_path(entry)
    original = path.read_bytes()
    embedder = HashEmbedder()
    pipeline.embedder = embedder
    text = _edited("Speaker three joins the watch.")

    def interrupted(**kwargs):
        raise palace.index.IndexError("process stopped after vectors were recorded")

    monkeypatch.setattr(palace.index, "commit_plan", interrupted)
    failed = fixture.bound.update_mirror(
        pipeline, entry, operation_id=identifier(), markdown=text, expected_sha256=_sha(original)
    )
    assert _outcome(failed, entry)[1] == "publication-failed" and embedder.calls
    embedded = len(embedder.calls)
    monkeypatch.undo()
    resumed = fixture.bound.derive(pipeline, entry, operation_id=identifier())
    assert len(embedder.calls) == embedded, "the interrupted update embedded again"
    assert _outcome(resumed, entry) == ("searchable", None) and path.read_text() == text
    assert entry in _hits(fixture, "Speaker three joins the watch")


def test_an_exchange_over_unexpected_bytes_is_undone(tmp_path: Path) -> None:
    """Failure mode: a write displaces bytes it did not expect (an edit made after the
    caller read the mirror) and loses or retains them instead of leaving them in place."""
    from biblios.mirrors import Provenance, write_mirror

    path = tmp_path / "entry.md"
    path.write_bytes(b"user edit")
    provenance = Provenance(tmp_path / "palace", "update", None, None, None, None)
    with pytest.raises(ConsumerError) as refused:
        write_mirror(
            path, b"new bytes", expected=_sha(b"what the caller saw"), provenance=provenance
        )
    assert refused.value.code == "mirror-changed-concurrently"
    assert path.read_bytes() == b"user edit", "the unexpected edit was displaced"
    # Biblios's own staged bytes are kept under a retained name too: deleting them after
    # a compare would race a writer that opened or renamed over the staging file.
    kept = retained_files(tmp_path, "entry")
    assert [file.read_bytes() for file in kept] == [b"new bytes"], "staging bytes not retained"
    assert not (tmp_path / "entry.partial").exists(), "staging name left occupied"


# ---- review-driven proofs (CODE-F001, F002, F003, F008) ------------------------------


def test_a_crash_after_the_exchange_keeps_the_displaced_bytes(tmp_path: Path, monkeypatch) -> None:
    """Failure mode: an interruption between the exchange and retention strands the
    displaced bytes under the staging name, and the retry skips them."""
    import biblios.mirrors as mirrors

    path = tmp_path / "entry.md"
    previous = b"the displaced version"
    path.write_bytes(previous)
    provenance = mirrors.Provenance(
        tmp_path / "palace", "source-replaced", "cas-old", _sha(previous), "op", 3
    )
    original = mirrors._rename

    def crash_after_swap(source, target, flag):
        original(source, target, flag)
        if flag == "swap":
            raise KeyboardInterrupt("simulated crash")

    monkeypatch.setattr(mirrors, "_rename", crash_after_swap)
    with pytest.raises(KeyboardInterrupt):
        mirrors.write_mirror(path, b"new", expected=_sha(previous), provenance=provenance)
    monkeypatch.setattr(mirrors, "_rename", original)
    assert path.with_suffix(".partial").read_bytes() == previous

    outcome = mirrors.write_mirror(path, b"new", expected=_sha(previous), provenance=provenance)
    assert path.read_bytes() == b"new"
    assert [file.read_bytes() for file in outcome.retained] == [previous], (
        "the interrupted displaced bytes were not retained"
    )
    record = mirrors.retention_record(tmp_path / "palace", outcome.retained[0])
    assert record is not None and (record["reason"], record["source_cas_id"]) == (
        "interrupted-write",
        "cas-old",
    ), "the interrupted bytes lost their recorded provenance"


@pytest.mark.parametrize("mode", ("rename-save", "in-place", "open-descriptor"))
def test_discarding_staging_keeps_whatever_a_concurrent_writer_put_there(
    tmp_path: Path, mode: str
) -> None:
    """Failure mode: discarding Biblios's own unpublished mirror deletes bytes a user
    saved, wrote in place, or is still writing through an open descriptor."""
    import os

    from biblios.mirrors import Provenance, discard_staged

    path = tmp_path / "entry.md"
    own = b"biblios staged bytes"
    path.write_bytes(own)
    stream = None
    if mode == "rename-save":
        saved = tmp_path / "save.tmp"
        saved.write_bytes(b"user saved this")
        os.replace(saved, path)
    elif mode == "in-place":
        path.write_bytes(b"user wrote in place")
    else:
        stream = path.open("ab")
    provenance = Provenance(tmp_path / "palace", "staging-discarded", None, None, "op", 1)
    kept = discard_staged(path, own, provenance)
    if stream is not None:
        stream.write(b" and kept writing")
        stream.close()
    assert len(kept) == 1, "the staged file was deleted, not retained"
    assert not path.exists()
    expected = {
        "rename-save": b"user saved this",
        "in-place": b"user wrote in place",
        "open-descriptor": own + b" and kept writing",
    }[mode]
    assert kept[0].read_bytes() == expected, "a concurrent writer's bytes were lost"


def test_a_digest_bound_retirement_never_takes_bytes_written_meanwhile(
    tmp_path: Path, monkeypatch
) -> None:
    """Failure mode: retiring the core's own bytes moves away a user's write that landed
    between the ownership check and the move."""
    import biblios.mirrors as mirrors
    from biblios.mirrors import Provenance, retire_mirror

    path = tmp_path / "entry.md"
    path.write_bytes(b"own staging")
    own = _sha(b"own staging")
    original = mirrors._retain

    def user_writes_first(file, root, entry_id, provenance, label=None):
        file.write_bytes(b"user edit")  # lands after the caller's check
        return original(file, root, entry_id, provenance, label)

    monkeypatch.setattr(mirrors, "_retain", user_writes_first)
    provenance = Provenance(tmp_path / "palace", "staging", None, None, None, None)
    with pytest.raises(ConsumerError) as refused:
        retire_mirror(path, provenance=provenance, expected=own)
    assert refused.value.code == "mirror-changed-concurrently"
    assert path.read_bytes() == b"user edit"
    assert [p.name for p in tmp_path.iterdir() if ".retained-" in p.name] == []
