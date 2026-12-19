"""The bounded verified preservation import and the explicit first-ingestion route
(ONE-10, ONE-12): a shelf written by an earlier release keeps answering for every entry
whose mirror and committed rows are exactly what its record says, with zero embedding,
and nothing else becomes searchable, converted or rewritten without an explicit call."""

from __future__ import annotations

import dataclasses
import hashlib
from pathlib import Path

import pytest

from biblios.control import ConsumerError
from biblios.derived import ACCEPTED_MARKER, DERIVED_NAME, VOLATILE_NAME, DerivedStore
from biblios.entries import EntryMetadata
from biblios.testing import HashEmbedder, OverlapReranker
from tests.support import make_shelf


def _legacy(shelf, entry_ids, *, never_converted=()) -> None:
    """Rewrite a shelf this release built into an earlier release's shape: the conversion
    keys in entry metadata and no derived or volatile store, no accepted marker."""
    store = DerivedStore(shelf.palace_store, read_only=True)
    records = store.records(list(entry_ids))
    store.close()
    for entry_id in entry_ids:
        record = records[entry_id]
        metadata = EntryMetadata.from_mapping(shelf._live()[entry_id].metadata)
        # An earlier release indexed its mirror's bytes exactly, the name section inside
        # the mirror: rewrite each mirror to the bytes this release's index holds.
        mirror = shelf.mirror_path(entry_id)
        indexed = _indexed_bytes(mirror.read_bytes(), shelf._live()[entry_id].name)
        mirror.write_bytes(indexed)
        keys = {
            "converter": record.converter,
            "converter_version": record.converter_version,
            "mirror_sha256": hashlib.sha256(indexed).hexdigest(),
            "source_cas_id": record.source_cas_id or "",
            "conversion": record.conversion,
        }
        if entry_id in never_converted:
            keys = {**keys, "conversion": "", "mirror_sha256": "", "source_cas_id": ""}
            shelf.mirror_path(entry_id).unlink()
        shelf._set_metadata(entry_id, dataclasses.replace(metadata, legacy=keys))
    for name in (DERIVED_NAME, VOLATILE_NAME):
        for suffix in ("", "-wal", "-shm"):
            (shelf.palace_store / (name + suffix)).unlink(missing_ok=True)
    (shelf.palace_store / ACCEPTED_MARKER).unlink(missing_ok=True)


def _indexed_bytes(data: bytes, name: str) -> bytes:
    from biblios.core import FILENAME_HEADING

    gap = "" if data.endswith(b"\n\n") else "\n" if data.endswith(b"\n") else "\n\n"
    return data + (gap + "## " + FILENAME_HEADING + "\n\n" + name + "\n").encode()


def _outcomes(result) -> dict[str, tuple[str, str | None]]:
    return {item.entry_id: (item.outcome, item.code) for item in result.entries}


@pytest.fixture
def legacy(tmp_path: Path):
    shelf, settings = make_shelf(tmp_path)
    with shelf:
        shelf.mkdir("notes")
        embedder = HashEmbedder()
        ids = {
            name: shelf.add(f"notes/{name}.md", text).affected_entry_ids[0]
            for name, text in (
                ("matched", b"# M\n\nlighthouse keepers\n"),
                ("edited", b"# E\n\nharbour pilots\n"),
                ("missing", b"# G\n\ntide tables\n"),
                ("fresh", b"# F\n\nkelp forests\n"),
            )
        }
        shelf.reconcile(settings, embedder=embedder)
        _legacy(shelf, list(ids.values()), never_converted={ids["fresh"]})
        edited = shelf.mirror_path(ids["edited"])
        edited.write_bytes(edited.read_bytes() + b"\nseaward beacons\n")
        shelf.mirror_path(ids["missing"]).unlink()
        yield shelf, settings, ids


def test_only_exactly_matched_entries_are_imported_with_no_embedding_or_writes(legacy):
    shelf, settings, ids = legacy
    embedder = HashEmbedder()
    revision = shelf.revision
    mirrors = {
        entry_id: (path.read_bytes(), path.stat().st_ino)
        for entry_id in ids.values()
        if (path := shelf.mirror_path(entry_id)).exists()
    }
    result = shelf.reconcile(settings, embedder=embedder)
    assert _outcomes(result) == {
        ids["matched"]: ("searchable", None),
        ids["edited"]: ("pending", "legacy-unmatched"),
        ids["missing"]: ("pending", "legacy-unmatched"),
        ids["fresh"]: ("pending", "legacy-unmatched"),
    }
    assert embedder.calls == [] and shelf.revision == revision
    assert {
        entry_id: (path.read_bytes(), path.stat().st_ino)
        for entry_id in ids.values()
        if (path := shelf.mirror_path(entry_id)).exists()
    } == mirrors
    hits = shelf.search("lighthouse", embedder=embedder, reranker=OverlapReranker()).hits
    assert {hit.entry_id for hit in hits} == {ids["matched"]}
    pilots = shelf.search("pilots", embedder=embedder, reranker=OverlapReranker())
    assert ids["edited"] not in {hit.entry_id for hit in pilots.hits}
    # The import runs once: a second call has nothing to do and spends nothing.
    queries = len(embedder.calls)  # the searches above embedded their queries only
    again = shelf.reconcile(settings, embedder=embedder)
    assert again.entries == () and len(embedder.calls) == queries


def test_an_unmatched_entry_is_reindexed_only_when_named_and_never_converted(legacy):
    shelf, settings, ids = legacy
    embedder = HashEmbedder()
    shelf.reconcile(settings, embedder=embedder)
    named = shelf.reconcile(settings, embedder=embedder, entry_ids=[ids["edited"]])
    assert _outcomes(named) == {ids["edited"]: ("searchable", None)}
    hits = shelf.search("beacons", embedder=embedder, reranker=OverlapReranker()).hits
    assert hits[0].entry_id == ids["edited"]
    missing = shelf.reconcile(settings, embedder=embedder, entry_ids=[ids["missing"]])
    assert _outcomes(missing) == {ids["missing"]: ("isolated:mirror-missing", None)}
    assert not shelf.mirror_path(ids["missing"]).exists()


def test_first_ingestion_is_explicit_and_only_for_an_entry_never_converted(legacy):
    shelf, settings, ids = legacy
    embedder = HashEmbedder()
    with pytest.raises(ConsumerError, match="import-pending"):
        shelf.grant_first_ingestion("notes/fresh.md")
    shelf.reconcile(settings, embedder=embedder)
    with pytest.raises(ConsumerError, match="converted-before"):
        shelf.grant_first_ingestion("notes/missing.md")  # converted once: never recreated
    with pytest.raises(ConsumerError, match="converted-before"):
        shelf.grant_first_ingestion("notes/matched.md")
    assert (
        shelf.reconcile(settings, embedder=embedder, entry_ids=[ids["fresh"]])
        .outcome(ids["fresh"])
        .code
        == "legacy-unmatched"
    )  # naming alone never converts
    assert shelf.grant_first_ingestion("notes/fresh.md") is True
    assert shelf.grant_first_ingestion("notes/fresh.md") is False  # idempotent
    result = shelf.reconcile(settings, embedder=embedder, entry_ids=[ids["fresh"]])
    assert _outcomes(result) == {ids["fresh"]: ("searchable", None)}
    hits = shelf.search("kelp", embedder=embedder, reranker=OverlapReranker()).hits
    assert hits[0].entry_id == ids["fresh"]


def _grant_candidates(tmp_path, names=("first.txt", "other.txt")):
    shelf, settings = make_shelf(tmp_path)
    with shelf:
        ids = [shelf.add(name, name.encode()).entry_id for name in names]
        shelf.reconcile(settings, embedder=HashEmbedder())
        _legacy(shelf, ids, never_converted=set(ids))
        shelf.reconcile(settings, embedder=HashEmbedder())
    return shelf.root, settings, ids


def test_grant_retry_cannot_approve_a_reused_path(tmp_path: Path, capsys):
    from biblios import cli, open_shelf

    for state in ("active", "consumed", "deleted", "already-granted"):
        root, settings, (original, other) = _grant_candidates(tmp_path / state)
        if state == "already-granted":
            with open_shelf(root) as shelf:
                assert shelf.grant_first_ingestion("first.txt", operation_id="separate")
        command = ["grant", "--shelf", str(root), "first.txt", "--operation-id", "vouch"]
        assert cli.main(command) == 0
        expected = "false" if state == "already-granted" else "true"
        assert capsys.readouterr().out.strip() == expected
        with open_shelf(root) as writer:
            if state in ("consumed", "deleted"):
                writer.reconcile(settings, embedder=HashEmbedder(), entry_ids=[original])
                assert writer.mirror_path(original).is_file()
            assert not writer.grant_first_ingestion("first.txt", operation_id="vouch")
            if state == "deleted":
                writer.remove("first.txt")
            else:
                writer.rename("first.txt", "moved.txt")
            writer.rename("other.txt", "first.txt")
            revision = writer.revision
        assert cli.main(command) == 1, f"grant key followed the reused path when {state}"
        assert "operation-conflict" in capsys.readouterr().err
        with open_shelf(root) as fresh:
            result = fresh.reconcile(settings, embedder=HashEmbedder(), entry_ids=[other])
            assert result.outcome(other).code == "legacy-unmatched"
            assert not fresh.mirror_path(other).exists() and fresh.revision == revision
            assert fresh.grant_first_ingestion("first.txt", operation_id="new-approval")


def test_interrupted_grant_rolls_back_permission_and_remembers_the_entry(tmp_path, monkeypatch):
    from contextlib import contextmanager

    from biblios import core, open_shelf

    root, settings, (first, other) = _grant_candidates(tmp_path)
    with open_shelf(root) as shelf:
        revision = shelf.revision
        original = core.transaction

        @contextmanager
        def abort(db):
            with original(db):
                yield db
                raise OSError("grant commit failed")

        with monkeypatch.context() as fault:
            fault.setattr(core, "transaction", abort)
            with pytest.raises(OSError, match="grant commit failed"):
                shelf.grant_first_ingestion("first.txt", operation_id="approval")
    with open_shelf(root) as owner:
        check = owner.reconcile(settings, embedder=HashEmbedder(), entry_ids=[first])
        assert check.outcome(first).code == "legacy-unmatched" and owner.revision == revision
        assert not owner.mirror_path(first).exists()
        owner.rename("first.txt", "moved.txt")
        owner.rename("other.txt", "first.txt")
        with pytest.raises(ConsumerError, match="operation-conflict"):
            owner.grant_first_ingestion("first.txt", operation_id="approval")
        assert not owner.mirror_path(other).exists()
        assert owner.grant_first_ingestion("first.txt", operation_id="another-approval")


def test_waiting_grant_rechecks_the_original_path(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from biblios import consumer, open_shelf

    root, settings, ids = _grant_candidates(tmp_path)
    waiting, resume = Event(), Event()
    acquire = consumer.writer_lock

    def pause(*args, **kwargs):
        if kwargs["operation"] == "biblios grant-first-ingestion":
            waiting.set()
            assert resume.wait(15)
        return acquire(*args, **kwargs)

    with open_shelf(root) as shelf, ThreadPoolExecutor(max_workers=1) as pool:
        monkeypatch.setattr(consumer, "writer_lock", pause)
        future = pool.submit(shelf.grant_first_ingestion, "first.txt", operation_id="approval")
        try:
            assert waiting.wait(15)
            shelf.rename("first.txt", "moved.txt")
            shelf.rename("other.txt", "first.txt")
            report = shelf.reconcile(settings, embedder=HashEmbedder(), entry_ids=ids)
            assert report.outcome(ids[0]).code == "legacy-unmatched"
        finally:
            resume.set()
        with pytest.raises(ConsumerError, match="operation-conflict"):
            future.result(timeout=15)
        check = shelf.reconcile(settings, embedder=HashEmbedder(), entry_ids=ids)
        assert all(check.outcome(entry).code == "legacy-unmatched" for entry in ids)


def test_upgrade_remembers_live_and_consumed_approvals_before_removal(tmp_path):
    import sqlite3
    from contextlib import closing

    from biblios import open_shelf

    names = ("live.txt", "used.txt", "other.txt")
    root, settings, ids = _grant_candidates(tmp_path, names)
    with open_shelf(root) as shelf:
        assert shelf.grant_first_ingestion("live.txt", operation_id="live")
        assert shelf.grant_first_ingestion("used.txt", operation_id="used")
        shelf.reconcile(settings, embedder=HashEmbedder(), entry_ids=[ids[1]])
        assert shelf.mirror_path(ids[1]).is_file()
    # A released writer kept just the active permission and the accepted stage.
    with closing(sqlite3.connect(shelf.palace_store / VOLATILE_NAME)) as db, db:
        db.execute("DELETE FROM meta WHERE key='grant-keys'")
        db.execute("DELETE FROM curation_requests WHERE request_id LIKE 'grant:%'")
    with open_shelf(root) as upgraded:
        upgraded.remove("used.txt")
        for key in ("live", "used"):
            with pytest.raises(ConsumerError, match="operation-conflict"):
                upgraded.grant_first_ingestion("other.txt", operation_id=key)
        check = upgraded.reconcile(settings, embedder=HashEmbedder(), entry_ids=[ids[0], ids[2]])
        assert check.outcome(ids[0]).outcome == "searchable"
        assert check.outcome(ids[2]).code == "legacy-unmatched"


def test_indexing_checks_the_approved_entry_before_first_conversion(tmp_path):
    import sqlite3
    from contextlib import closing

    from biblios import open_shelf

    root, settings, (first, other) = _grant_candidates(tmp_path)
    with open_shelf(root) as shelf:
        assert shelf.grant_first_ingestion("first.txt", operation_id="approval")
        replacement = shelf.stat("other.txt")
    with closing(sqlite3.connect(shelf.palace_store / VOLATILE_NAME)) as db, db:
        db.execute(
            "UPDATE grants SET entry_id=?, cas_id=? WHERE entry_id=?",
            (other, replacement.cas_id, first),
        )
    with open_shelf(root) as owner:
        embedder = HashEmbedder()
        result = owner.reconcile(settings, embedder=embedder, entry_ids=[other])
        assert not owner.mirror_path(other).exists(), "converted a substituted approval"
        assert not embedder.calls and result.outcome(other).code == "grant-evidence-invalid"


def _earlier_inputs(shelf, *entries):
    """The previous writer saved the same result without pinning the converter read."""
    import json
    import sqlite3
    from contextlib import closing

    with closing(sqlite3.connect(shelf.palace_store / DERIVED_NAME)) as db, db:
        for entry in entries:
            (raw,) = db.execute(
                "SELECT document FROM checkpoints WHERE entry_id=?", (entry,)
            ).fetchone()
            document = json.loads(raw)
            document.pop("input_checked", None)
            db.execute(
                "UPDATE checkpoints SET document=? WHERE entry_id=?",
                (json.dumps(document, sort_keys=True), entry),
            )


def _wrong_input(tmp_path, monkeypatch, *, stop):
    """Reproduce the released converter receiving a replacement under the original key."""
    from biblios import core, representation

    shelf, settings = make_shelf(tmp_path)
    with shelf:
        entry = shelf.add("a.txt", b"original lilac").entry_id
        convert = representation.drawbridge_converter(settings)

        def earlier(request):
            return convert(dataclasses.replace(request, source=b"replacement jasmine"))

        def interrupt(*args):
            raise OSError("interrupted earlier conversion")

        with monkeypatch.context() as old:
            old.setattr(representation, "drawbridge_converter", lambda settings: earlier)
            if stop != "accepted":
                point = {"converted": "_materialize", "staged": "_serve"}[stop]
                old.setattr(core._Run, point, interrupt)
            result = shelf.reconcile(settings, embedder=HashEmbedder())
        expected = {"converted": "pending", "accepted": "searchable", "staged": "recovery-required"}
        assert result.outcome(entry).outcome == expected[stop]
        _earlier_inputs(shelf, entry)
    return shelf.root, settings, entry


def test_upgrade_withholds_wrong_conversions_but_accepts_a_direct_edit(tmp_path, monkeypatch):
    """A verified index and the right source key can still belong to different inputs."""
    from biblios import BoundShelf, open_shelf
    from biblios.search import MirrorUnavailable

    root, settings, entry = _wrong_input(tmp_path, monkeypatch, stop="accepted")
    with open_shelf(root) as owner:
        path = owner.mirror_path(entry)
        original = path.read_bytes()
        assert b"replacement jasmine" in original and owner.download(entry) == b"original lilac"
        assert not owner.search("jasmine", embedder=HashEmbedder(), rerank=False).hits, (
            "stale conversion served"
        )
        with pytest.raises(MirrorUnavailable, match="conversion-source-mismatch"):
            owner.read(entry)
        bound = BoundShelf(owner.local_binding(), owner)
        with pytest.raises(ConsumerError, match="donor-not-complete"):
            bound.donor(entry)
        assert owner.verify().mirrors[entry] == "conversion-source-mismatch"
        embedder = HashEmbedder()
        checked = owner.reconcile(settings, embedder=embedder, sweep=True)
        assert checked.outcome(entry).outcome == "isolated:conversion-source-mismatch"
        assert not embedder.calls and path.read_bytes() == original

        # An independent edit keeps the earlier header. Only the converter's
        # own saved result can supply evidence of its input.
        path.write_bytes(original.replace(b"replacement jasmine", b"reviewed lilac"))
        assert owner.read(entry).mirror_state == "pending-reindex"
        owner.reconcile(settings, embedder=embedder, sweep=True)
        assert "reviewed lilac" in bound.read(entry).text and owner.verify().ok


def test_upgrade_refuses_reuse_before_an_authorized_conversion(tmp_path, monkeypatch):
    """An interrupted older checkpoint must neither be published nor retried by default."""
    from biblios import open_shelf
    from tests.consumer_fixtures import identifier

    root, settings, entry = _wrong_input(tmp_path, monkeypatch, stop="converted")
    with open_shelf(root) as fresh:
        embedder = HashEmbedder()
        report = fresh.verify()
        assert not report.ok and any("conversion-source-mismatch" in p for p in report.problems)
        result = fresh.reconcile(settings, embedder=embedder, entry_ids=[entry])
        assert not fresh.mirror_path(entry).exists(), "reused a different input"
        assert result.outcome(entry).code == "conversion-source-mismatch"
        assert not embedder.calls
        request = dict(entry_ids=(entry,), retry_uncertain=True, operation_id=identifier())
        fixed = _bring(fresh, settings, embedder, **request)
        assert fixed.outcome(entry).outcome == "searchable"
        assert "original lilac" in fresh.read(entry).text
        calls = len(embedder.calls)
    with open_shelf(root) as reopened:
        replay = _bring(reopened, settings, embedder, **request)
        assert (
            replay.replayed and replay.accepted == fixed.accepted and len(embedder.calls) == calls
        )


def test_retry_permission_does_not_replace_required_checkpoint_evidence(tmp_path, monkeypatch):
    """A request to convert again must still respect the caller's original evidence rules."""
    from biblios import open_shelf
    from tests.test_core import _Holding

    root, settings, entry = _wrong_input(tmp_path, monkeypatch, stop="converted")
    with open_shelf(root) as owner:
        authority = _Holding()
        embedder = HashEmbedder()
        result = _bring(
            owner, settings, embedder, authority=authority, entry_ids=(entry,), retry_uncertain=True
        )
        assert result.outcome(entry).code == "checkpoint-unsealed", "unchecked earlier conversion"
        assert not authority.sealed and not embedder.calls and not owner.mirror_path(entry).exists()


def test_an_older_pending_publication_stays_withheld_until_disposition(tmp_path, monkeypatch):
    """An earlier writer could already have staged rows from the wrong source."""
    from biblios import BoundShelf, discard_stage, open_shelf, pending_stages

    root, settings, entry = _wrong_input(tmp_path, monkeypatch, stop="staged")
    with open_shelf(root) as fresh:
        bound = BoundShelf(fresh.local_binding(), fresh)
        (before,) = pending_stages(bound).stages
        assert not before.serving
        embedder = HashEmbedder()
        held = _bring(fresh, settings, embedder, entry_ids=(entry,), retry_uncertain=True)
        assert not held.accepted and not embedder.calls, "promoted an obsolete conversion"
        assert held.outcome(entry).code == "conversion-source-mismatch"
        assert held.outcome(entry).stage_sha256 == before.stage_sha256
        assert pending_stages(bound).stages == (before,)
        assert discard_stage(bound, entry, before.stage_sha256)
        fixed = _bring(fresh, settings, embedder, entry_ids=(entry,), retry_uncertain=True)
        assert fixed.outcome(entry).outcome == "searchable"
        assert "original lilac" in fresh.read(entry).text


def test_missing_conversion_cannot_clear_an_input_mismatch(tmp_path, monkeypatch):
    """Losing a saved conversion must not make otherwise withheld rows readable."""
    import sqlite3
    from contextlib import closing

    from biblios import open_shelf
    from biblios.search import MirrorUnavailable

    root, _, entry = _wrong_input(tmp_path, monkeypatch, stop="accepted")
    with closing(sqlite3.connect(root / "palace" / DERIVED_NAME)) as db, db:
        assert db.execute("DELETE FROM checkpoints WHERE entry_id=?", (entry,)).rowcount == 1
    with open_shelf(root) as fresh:
        assert fresh.download(entry) == b"original lilac"
        assert not fresh.search("jasmine", embedder=HashEmbedder(), rerank=False).hits, (
            "lost conversion admitted"
        )
        with pytest.raises(MirrorUnavailable, match="conversion-input-unverified"):
            fresh.read(entry)


def test_upgrade_of_an_opaque_conversion_requires_evidence_for_that_entry(tmp_path, monkeypatch):
    """An old custom result cannot testify which of several versions was converted."""
    from biblios import cleanup
    from tests.consumer_fixtures import consumer_fixture, identifier, lane_pipeline

    monkeypatch.setattr(cleanup, "wake", lambda shelf: None)
    fixture = consumer_fixture(tmp_path)
    try:
        bound = fixture.bound
        calls = []
        pipeline = lane_pipeline(fixture, calls)
        original = b"original lilac"
        one = bound.curate(fixture.request("one.txt", original)).mutation.affected_entry_ids[0]
        two = bound.curate(fixture.request("two.txt", b"stable iris")).mutation.affected_entry_ids[
            0
        ]
        shelf = bound._shelf
        convert = pipeline.converter

        def earlier(request):
            shelf.update("one.txt", b"replacement jasmine")
            answer = convert(dataclasses.replace(request, source=b"replacement jasmine"))
            shelf.update("one.txt", original)
            return answer

        with monkeypatch.context() as old:
            old.setattr(pipeline, "converter", earlier)
            assert bound.derive(pipeline, one, operation_id=identifier()).accepted
        assert bound.derive(pipeline, two, operation_id=identifier()).accepted
        _earlier_inputs(shelf, one, two)
        fresh = fixture.reopen()
        assert "stable iris" in fresh.read(two).text
        assert fresh.derive(pipeline, two, operation_id=identifier()).outcome(two).outcome == (
            "searchable"
        )
        fresh._shelf.set_tags("two.txt", ("kept",))
        assert "stable iris" in fresh.read(two).text
        assert fresh.download(one) == original
        path = shelf.mirror_path(one)
        wrong = path.read_bytes()
        assert b"replacement jasmine" in wrong
        with pytest.raises(ConsumerError, match="conversion-input-unverified"):
            fresh.read(one)
        assert not fresh.derive(pipeline, one, operation_id=identifier()).accepted
        assert path.read_bytes() == wrong
        request = dict(
            operation_id=identifier(),
            markdown="# Reviewed\n\noriginal lilac\n",
            expected_sha256=hashlib.sha256(wrong).hexdigest(),
        )
        fixed = fresh.update_mirror(pipeline, one, **request)
        assert fixed.accepted and "original lilac" in fresh.read(one).text
        assert fresh.update_mirror(pipeline, one, **request).replayed
        assert calls == [b"replacement jasmine", b"stable iris"]
    finally:
        fixture.close()


def test_a_file_at_the_path_is_never_granted_a_first_mirror(legacy):
    shelf, settings, ids = legacy
    shelf.reconcile(settings, embedder=HashEmbedder())
    shelf.mirror_path(ids["fresh"]).write_bytes(b"# Mine\n\nwritten by hand\n")
    with pytest.raises(ConsumerError, match="mirror-user-owned"):
        shelf.grant_first_ingestion("notes/fresh.md")
    assert shelf.mirror_path(ids["fresh"]).read_bytes() == b"# Mine\n\nwritten by hand\n"


def test_with_a_stage_authority_each_import_is_one_zero_embedding_stage(legacy):
    """Failure mode: an imported entry is served without the caller authorizing and
    promoting it, or its import stage embeds or writes Palace rows."""
    import uuid

    from biblios.consumer import BoundShelf
    from biblios.core import BringCurrentRequest, bring_current
    from biblios.pipeline import ConsumerPipeline
    from biblios.representation import default_policy, drawbridge_converter, envelope_renderer
    from tests.test_core import _Holding

    shelf, settings, ids = legacy
    embedder = HashEmbedder()
    holding = _Holding()
    holding.release = True
    pipeline = ConsumerPipeline(
        converter=drawbridge_converter(settings),
        renderer=envelope_renderer,
        input_view=None,
        policy=default_policy(),
        embedder=embedder,
    )
    result = bring_current(
        BoundShelf(shelf.local_binding(), shelf),
        BringCurrentRequest(str(uuid.uuid4()), None),
        pipeline=pipeline,
        authority=holding,
    )
    [accepted] = result.accepted
    assert accepted.entry_id == ids["matched"] and embedder.calls == []
    assert len(holding.authorized) == 1 and len(holding.promoted) == 1
    hits = shelf.search("lighthouse", embedder=embedder, reranker=OverlapReranker())
    assert {hit.stage_sha256 for hit in hits.hits} == {accepted.stage_sha256}


def _bring(shelf, settings, embedder, *, authority=None, control=None, **fields):
    import uuid

    from biblios.consumer import BoundShelf
    from biblios.control import CallControl
    from biblios.core import BringCurrentRequest, bring_current
    from biblios.pipeline import ConsumerPipeline
    from biblios.representation import default_policy, drawbridge_converter, envelope_renderer

    pipeline = ConsumerPipeline(
        converter=drawbridge_converter(settings),
        renderer=envelope_renderer,
        input_view=None,
        policy=default_policy(),
        embedder=embedder,
    )
    fields.setdefault("operation_id", str(uuid.uuid4()))
    operation = fields.pop("operation_id")
    entry_ids = fields.pop("entry_ids", None)
    return bring_current(
        BoundShelf(shelf.local_binding(), shelf),
        BringCurrentRequest(operation, entry_ids, **fields),
        pipeline=pipeline,
        authority=authority,
        control=control or CallControl(),
    )


def test_a_declined_import_proceeds_only_through_an_explicit_reembedding(legacy):
    """Failure mode: a verified import the caller declined is presented again on a later
    call, when it is named, or by a retry loop, instead of waiting for the caller's
    explicit re-embedding (which is then the only spend)."""
    from tests.test_core import _Declining

    shelf, settings, ids = legacy
    embedder = HashEmbedder()
    caller = _Declining()
    caller.release, caller.refuse = True, True
    matched = ids["matched"]
    first = _bring(shelf, settings, embedder, authority=caller)
    assert (first.outcome(matched).outcome, first.outcome(matched).code) == ("pending", "not-yet")
    asked = len(caller.authorized)
    for entry_ids in (None, (matched,)):  # a retry, then naming it
        again = _bring(shelf, settings, embedder, authority=caller, entry_ids=entry_ids)
        assert again.outcome(matched).code == "not-yet" and again.accepted == ()
    assert len(caller.authorized) == asked and embedder.calls == []
    caller.refuse = False
    chosen = _bring(shelf, settings, embedder, authority=caller, reembed=(matched,))
    assert chosen.outcome(matched).outcome == "searchable" and len(chosen.accepted) == 1
    assert embedder.calls  # the explicit re-embedding is the only spend


def test_the_import_replays_exactly_and_a_cancelled_batch_leaves_no_partial_record(
    legacy, monkeypatch
):
    """Failure mode: a replayed import call redoes work or answers differently; a call
    cancelled inside the import leaves a partial batch, marks the import done, or
    loses entries for the next call."""
    from biblios import core
    from biblios.control import CallControl

    shelf, settings, ids = legacy
    embedder = HashEmbedder()
    monkeypatch.setattr(core, "IMPORT_BATCH", 1)
    checks = []

    def cancelled() -> bool:
        checks.append(1)
        # The call's own check before the writer lock, then the import's first batch:
        # the third check is inside the import, before its second batch.
        return len(checks) == 3

    with pytest.raises(ConsumerError, match="cancelled"):
        _bring(shelf, settings, embedder, control=CallControl(cancelled=cancelled))
    store = DerivedStore(shelf.palace_store, read_only=True)
    recorded = {entry_id for entry_id in ids.values() if store.record(entry_id) is not None}
    assert len(recorded) == 1 and store.counter("legacy-import") == 0
    store.close()
    result = _bring(shelf, settings, embedder, operation_id="00000000-0000-4000-8000-000000000001")
    assert result.outcome(ids["matched"]).outcome == "searchable" and embedder.calls == []
    replay = _bring(shelf, settings, embedder, operation_id="00000000-0000-4000-8000-000000000001")
    assert replay.replayed and dataclasses.replace(replay, replayed=False) == result
    assert embedder.calls == []
