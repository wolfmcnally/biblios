"""Single-shelf search, and the citation path back to a path, a page and exact bytes."""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING

from castle import cas
from drawbridge.mirror import page_sections, sections
from palace import search as palace_search
from palace.index.embedder import Embedder
from palace.index.embedder_config import embedder_config_path
from palace.index.pacing import check_scope
from palace.rerank import Reranker, RerankStatus

from biblios.binding import local_backend, search_store
from biblios.control import CallControl, ConsumerError, controlled
from biblios.entries import Entry
from biblios.errors import BibliosError, UndeclaredEmbedderError
from biblios.progress import index_status
from biblios.row_index import RowCheck, RowHit
from biblios.shelf import Shelf

if TYPE_CHECKING:
    from palace.vector_cache import VectorCache

    from biblios.acceleration import VectorRoute
    from biblios.core import ReadObservation
    from biblios.distinct import DistinctReport, DistinctSources


@dataclass(frozen=True, slots=True)
class ManifestRow:
    """The accepted row of one served chunk and its membership proof.

    ``path`` is the audit path (hex SHA-256 nodes, nearest the leaf first) from this row's
    leaf to the ``chunk_root_sha256`` its stage signs; :func:`biblios.membership.verify`
    checks it against ``row_count`` and that root taken from the caller's own verified
    copy of the stage, never from the hit: membership binds a row to a root and a count,
    and only that stage binds them to the entry."""

    chunk_id: str
    position: int
    body_sha256: str
    input_sha256: str
    vector_sha256: str
    path: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ServedStage:
    """The accepted stage an answered entry was served from, with its exact canonical
    bytes. Biblios checked only consistency (the bytes hash to ``stage_sha256``, the
    accepted manifest hashes to the digest they carry, the mirror is exactly the stage's);
    authentication is the caller's check of ``stage_sha256`` against its own record."""

    shelf_id: str
    entry_id: str
    stage_sha256: str
    mirror_sha256: str
    content_sha256: str
    canonical: bytes


@dataclass(frozen=True, slots=True)
class Withheld:
    """An entry whose retrieved hits were withheld, why, and how many."""

    shelf_id: str
    entry_id: str
    category: str
    count: int


@dataclass(frozen=True, slots=True)
class Hit:
    shelf_id: str
    entry_id: str
    path: str
    heading: str | None
    chunk: str
    rrf_score: float
    bm25_score: float | None
    vec_distance: float | None
    rerank_score: float | None
    rerank_status: RerankStatus
    stage_sha256: str
    mirror_sha256: str
    content_sha256: str
    manifest: ManifestRow


@dataclass(frozen=True, slots=True)
class SearchResult:
    hits: tuple[Hit | RowHit, ...]
    rerank_status: RerankStatus
    withheld: tuple[Withheld, ...]
    """Entries whose chunks were retrieved but not served, each with its category."""
    stages: tuple[ServedStage, ...]
    """One per answered entry: the accepted stage its hits came from."""
    revision: int
    searchable_revision: int
    indexing: bool
    """The index has not matched the namespace in full since the last change; the hits
    are what the index holds now, not a complete answer."""
    observations: tuple[ReadObservation, ...] = ()
    """Withheld entries whose served rows or mirror disagreed with their accepted stage,
    for a write-grade call to verify (:class:`biblios.core.ReadObservation`). A search
    persists nothing; a writable binding's search also marks these entries."""
    vector_routes: tuple[VectorRoute, ...] | None = None
    """How the shelf's vector legs were served when the search was accelerated; ``None``
    when it ran the exact released search (:class:`biblios.acceleration.VectorRoute`)."""
    distinct: DistinctReport | None = None
    """How a one-result-per-source search went, whenever one was requested; ``None``
    otherwise (:class:`biblios.distinct.DistinctReport`)."""


@dataclass(frozen=True, slots=True)
class Page:
    """A mirror page: a ``## Page N`` section where the mirror has them, else a ``##`` section."""

    entry: Entry
    page: int | None
    text: str
    page_count: int
    mirror_state: str = "searchable"
    """``searchable``, or ``pending-reindex`` for validated bytes not yet indexed."""


def search(
    shelf: Shelf,
    query: str,
    *,
    limit: int = 5,
    embedder: Embedder | None = None,
    reranker: Reranker | None = None,
    rerank: bool = True,
    strict: bool = False,
    include_rows: bool = False,
    _vector_cache: VectorCache | None = None,
    _distinct: DistinctSources | None = None,
    _control: CallControl | None = None,
) -> SearchResult:
    """``_vector_cache`` and ``_distinct`` are internal to the bound seam
    (:meth:`biblios.consumer.BoundShelf.search` passes its admitted acceleration and its
    fenced distinct request)."""
    _check_mode(include_rows, _distinct)
    store = shelf.palace_store
    local_backend(store)
    if not embedder_config_path(store).exists():
        raise UndeclaredEmbedderError(f"no embedder selector declared at {store}")
    status = index_status(shelf, include_rows=include_rows)
    revision, searchable_revision, indexing = (
        status.revision,
        status.searchable_revision,
        status.lagging,
    )
    if not status.built:
        return SearchResult(
            (),
            "disabled",
            (),
            (),
            revision,
            searchable_revision,
            indexing,
            vector_routes=None if _vector_cache is None else (),
            distinct=None if _distinct is None else _distinct_report(None, 0, limit),
        )
    # One prepared search with per-hit evidence: each returned hit carries the exact
    # stored body, embedding-input digest and vector bytes read in the retrieval's own
    # snapshot, which the serving check compares with the entry's accepted manifest.
    prepared = palace_search.prepare_search(
        query=query,
        store=search_store(store),
        limit=limit,
        rerank_in=max(limit, 20),
        rerank_enabled=rerank,
        strict=strict,
        embedder=embedder,
        injected_reranker=reranker is not None,
        evidence=True,
    )
    ranked, hits, checks, report = _execute(
        [shelf],
        prepared,
        palace_search.execute_prepared_search,
        lambda hit: (shelf, hit, hit.chunk_id),
        reranker,
        _vector_cache,
        _distinct,
        limit,
        _control,
        include_rows,
    )
    served = checks[shelf.shelf_id]
    return SearchResult(
        hits=hits,
        rerank_status=ranked.status,
        withheld=served.withheld(),
        stages=served.stages(),
        revision=revision,
        searchable_revision=searchable_revision,
        indexing=indexing
        or served.rows.incomplete
        or (include_rows and index_status(shelf).lagging),
        observations=served.observations(),
        vector_routes=_routes(ranked.vector_cache, lambda _store: shelf.shelf_id),
        distinct=report,
    )


def _check_mode(include_rows: bool, distinct) -> None:
    if type(include_rows) is not bool or (include_rows and distinct is not None):
        raise ConsumerError("request-invalid", stage="search")


def _distinct_report(outcome, returned: int, limit: int, refused: int = 0):
    from biblios.distinct import report

    return report(outcome, returned, limit, refused)


class _RerankerFence:
    """The last check before entering an injected scorer, after caller controls."""

    def __init__(self, provider: Reranker, control: CallControl | None) -> None:
        self.provider, self.control = provider, control

    def score(self, query, texts):
        def send():
            check_scope()
            return self.provider.score(query, texts)

        return send() if self.control is None else controlled(send, self.control, "search")

    def probe(self) -> None:
        if self.control is None:
            self.provider.probe()
        else:
            controlled(self.provider.probe, self.control, "search")

    def close(self) -> None:
        pass  # Injected providers remain caller-owned.


@contextmanager
def _locked_members(members: Iterable[Shelf], control: CallControl | None) -> Iterator[None]:
    """Use the same lock order for stack admission, assembly and final validation."""
    from biblios.cleanup import locked

    with ExitStack() as locks:
        for shelf in sorted(members, key=lambda s: (s._namespace_id, s.shelf_id)):
            locks.enter_context(locked(shelf, control, "search"))
        yield


def _execute(
    members,
    prepared,
    execute,
    locate,
    reranker,
    vector_cache,
    distinct,
    limit,
    control,
    include_rows,
):
    """Admit before disclosure, then judge the returned hits on fresh authority."""
    from palace.index import call_scope
    from palace.prepared import CandidatePolicy, DistinctResults

    from biblios.cleanup import searching
    from biblios.distinct import _Selection

    checks = {}
    stores = {}
    with ExitStack() as stack:
        for member in members:
            stack.enter_context(searching(member, control))
            check = _ServingCheck(member, include_rows)
            stack.callback(check.close)
            checks[member.shelf_id] = check
            stores[member.palace_store.resolve()] = check

        refused = 0

        def allow(evidence):
            nonlocal refused
            if control is not None:
                control.check("search")
            check = stores[evidence.store.resolve()]
            if check.admit(evidence):
                return True
            refused += 1
            return False

        def unverified(store, path, status):
            nonlocal refused
            if control is not None:
                control.check("search")
            refused += 1
            if path:
                target = stores[store.resolve()]
                if path.startswith("rows/"):
                    target.withhold_row(path)
                else:
                    target.damaged(Path(path).stem, status)

        def stale():
            return any(check.stale() for check in checks.values())

        selection = _Selection(distinct, locate, checks) if distinct is not None else None
        exclude = not include_rows and any(member._table_store for member in members)
        with call_scope(cancelled=stale):
            ranked = execute(
                prepared,
                reranker=None if reranker is None else _RerankerFence(reranker, control),
                vector_cache=vector_cache,
                distinct=None if selection is None else DistinctResults(selection.key, limit),
                candidate_policy=CandidatePolicy(
                    allow, exclude_directory="rows" if exclude else None, on_unverified=unverified
                ),
            )
        # A single rename can change many paths. Recheck the complete result
        # under one shelf view, after all ranking and grouping callbacks.
        stack.enter_context(_locked_members(members, control))
        if selection is not None:
            hits = selection.assemble(ranked.hits, ranked.status)
            report = _distinct_report(ranked.distinct, len(hits), limit, refused)
        else:
            hits = []
            report = None
            evidence = ranked.evidence or ()
            for index, item in enumerate(ranked.hits):
                shelf, raw, _ = locate(item)
                hit = checks[shelf.shelf_id].hit(
                    raw, ranked.status, evidence[index] if index < len(evidence) else None
                )
                if hit is not None:
                    hits.append(hit)
        return ranked, tuple(hits), checks, report


def _routes(outcomes, shelf_of):
    if outcomes is None:
        return None
    from biblios.acceleration import routes

    return routes(outcomes, shelf_of)


OBSERVED = {
    "mirror-changed": "mirror-changed",
    "body-mismatch": "rows-mismatch",
    "proof-invalid": "rows-mismatch",
    "chunk-unaccepted": "missing-rows",
    "proof-missing": "missing-rows",
    "store-unreadable": "missing-rows",
    "input-mismatch": "rows-mismatch",
    "vector-mismatch": "rows-mismatch",
}
"""The withholding categories a write-grade call can verify, by observation category:
a mirror that is no longer the accepted bytes; a served body or an accepted per-hit row
or node that disagrees with the signed stage; and a served chunk with no accepted row,
node or readable Palace row. Record categories (not live, not accepted, a commit in
flight or during the read, an inconsistent stage, no derived store) are not reported."""


def path_statement(nodes: int) -> str:
    """The one keyed read of a hit's audit path: a primary-key seek per node (entry, lo,
    hi), so its cost depends on the path length, never on the entry's size."""
    keys = ", ".join("(?, ?)" for _ in range(nodes))
    return (
        f"SELECT lo, hi, hash FROM accepted_nodes WHERE entry_id=? AND (lo, hi) IN (VALUES {keys})"
    )


_EVIDENCE_STATUS = {
    "missing-local-row": "store-unreadable",
    "body-hash-mismatch": "body-mismatch",
    "missing-vector": "vector-mismatch",
    "malformed-vector": "vector-mismatch",
    "missing-input-digest": "input-mismatch",
}
"""Palace's per-hit statuses other than ``verified``, as withholding categories; any
status not named (a remote vector leg) withholds as ``evidence-missing``."""


def _evidence_refusal(evidence, entry_id: str, chunk_id: str, row) -> str | None:
    """Step 5: the withholding category for one hit's evidence, or ``None`` when its
    exact stored body, input digest and vector bytes match the accepted row."""
    import hashlib

    if evidence is None or evidence.chunk_id != chunk_id:
        return "evidence-missing"
    if evidence.status != "verified":
        return _EVIDENCE_STATUS.get(evidence.status, "evidence-missing")
    if evidence.path is None or Path(evidence.path).stem != entry_id:
        return "proof-invalid"
    if (
        not isinstance(evidence.body, str)
        or hashlib.sha256(evidence.body.encode("utf-8")).hexdigest() != row.body_sha256
    ):
        return "body-mismatch"
    if evidence.input_sha256 != row.input_sha256:
        return "input-mismatch"
    if (
        not isinstance(evidence.vector_f32, bytes)
        or hashlib.sha256(evidence.vector_f32).hexdigest() != row.vector_sha256
    ):
        return "vector-mismatch"
    return None


class _ServingCheck:
    """The interim per-hit check, in order, per query (plan decision 10).

    Before scoring and again at assembly, verify (1) liveness and path from one validated
    Castle read of the entry and its parent chain (bounded by the hits, never by the shelf); (2) the
    entry's accepted record with an even ``served_seq``; (3) the accepted stage's exact
    canonical bytes hashing to the record's stage digest, naming this entry, its source
    and its mirror digest, and signing a membership root (a ``biblios.stage/1`` stage
    signs none: ``proof-missing``); and the mirror's exact bytes hashing to the stage's
    mirror digest (always hashed: a stat identity never decides what is served). Per hit:
    (4) the chunk's accepted row, read by key, and its audit path, read by key in one
    statement (O(log n) rows), reaching the signed root at the row's position of the
    signed count (``proof-missing`` when a node is absent, ``proof-invalid`` when the path
    does not reach it); (5) Palace's per-hit evidence, read in the retrieval's own
    snapshot (``palace.prepared.HitEvidence``), ``verified`` for this chunk of this entry,
    with its exact stored body hashing to the row's body hash, its committed
    embedding-input digest equal to the row's, and its exact stored vector bytes hashing
    to the row's vector hash; (6) ``served_seq`` re-read unchanged. Any failure withholds
    that entry's hits, reported with its category. Unverified: heading, scores and
    snippet. Residuals: a chunk omitted from the results and tampering with the keyword
    index alone are not detected per query.

    Granularity: a failure of steps 1-3 (including ``mirror-changed``) withholds every hit
    of the entry; a failure of steps 4-6 withholds only that hit, so the entry's other
    individually proven hits are still served. A served-row or mirror failure is also
    reported as a :class:`~biblios.core.ReadObservation`, a hint for a write-grade call
    to verify, never acted on by a reader.
    """

    def __init__(self, shelf: Shelf, include_rows: bool = False) -> None:
        from biblios.derived import read_derived

        self.shelf = shelf
        self.rows = RowCheck(shelf, include_rows)
        self.store = read_derived(shelf.palace_store)
        self._candidates: dict[str, tuple | str] = {}
        self._approved: dict[str, tuple] = {}
        self._verified: dict[str, tuple | str] = {}
        self._withheld: dict[str, list] = {}
        self._served: dict[str, ServedStage] = {}
        self._seq: dict[str, int] = {}
        """Each verified entry's even ``served_seq``, which an observation names."""

    def close(self) -> None:
        if self.store is not None:
            self.store.close()

    def withheld(self) -> tuple[Withheld, ...]:
        return tuple(
            Withheld(self.shelf.shelf_id, entry_id, category, count)
            for entry_id, (category, count) in sorted(self._withheld.items())
        )

    def observations(self) -> tuple[ReadObservation, ...]:
        """One per withheld entry whose category is a served-row or mirror mismatch."""
        from biblios.core import ReadObservation

        return tuple(
            ReadObservation(entry_id, OBSERVED[category], self._seq[entry_id])
            for entry_id, (category, _count) in sorted(self._withheld.items())
            if category in OBSERVED and entry_id in self._seq
        )

    def stages(self) -> tuple[ServedStage, ...]:
        return tuple(self._served[key] for key in sorted(self._served))

    def _withhold(self, entry_id: str, category: str) -> None:
        held = self._withheld.setdefault(entry_id, [category, 0])
        held[1] += 1

    def _entry(self, entry_id: str) -> Entry | None:
        from biblios.entries import view

        # One validated read of the hit's entry and its parent chain: bounded by the
        # hits, never by the shelf.
        with self.shelf._mutex:
            record = self.shelf._entry(entry_id)
            if record is None or record.kind != "file":
                return None
            return view(record, self.shelf._chain(record), self.shelf._root_id)

    def _verify(self, entry_id: str) -> tuple | str:
        """Steps 1-3 for one entry: the served identity, or the withholding category."""
        from biblios.control import ConsumerError
        from biblios.core import _parse_stage, _source_issue
        from biblios.mirrors import MirrorInvalid, digest, read_mirror

        if self.store is None:
            return "derived-store-missing"
        entry = self._entry(entry_id)
        if entry is None:
            return "not-live"
        record = self.store.record(entry_id)
        if (
            record is None
            or record.state != "accepted"
            or not record.converted
            or record.accepted_stage_sha256 is None
            or record.source_cas_id != entry.cas_id
        ):
            return "not-accepted"
        if record.served_seq % 2:
            return "commit-in-flight"
        if issue := _source_issue(self.shelf, self.store, entry, record):
            return issue
        self._seq[entry_id] = record.served_seq
        row = self.store.conn.execute(
            "SELECT stage_sha256, canonical FROM accepted_stages WHERE entry_id=?", (entry_id,)
        ).fetchone()
        if row is None or row[0] != record.accepted_stage_sha256:
            return "stage-inconsistent"
        canonical = bytes(row[1])
        try:
            stage = _parse_stage(canonical, row[0])
        except ConsumerError:
            return "stage-inconsistent"
        planned = stage.entry
        if (
            planned.entry_id != entry_id
            or planned.action != "publish"
            or planned.source_cas_id != entry.cas_id
            or planned.mirror_sha256 != record.mirror_sha256
        ):
            return "stage-inconsistent"
        if planned.chunk_root_sha256 is None:
            return "proof-missing"
        try:
            data = read_mirror(self.shelf.mirror_path(entry_id), self.shelf.mirror_root)
        except MirrorInvalid:
            # An unsafe or unreadable mirror withholds only its entry; any other
            # failure is not an availability decision and propagates with its trace.
            data = None
        if data is None or digest(data) != planned.mirror_sha256:
            return "mirror-changed"
        return entry, record, stage

    def _row(self, entry_id: str, chunk_id: str, stage) -> ManifestRow | str:
        """The hit's accepted row with its audit path, or the withholding category."""
        from biblios import membership

        found = self.store.conn.execute(
            "SELECT position, body_sha256, input_sha256, vector_sha256 FROM accepted_chunks "
            "WHERE entry_id=? AND chunk_id=?",
            (entry_id, chunk_id),
        ).fetchone()
        if found is None:
            return "chunk-unaccepted"
        position, body, inputs, vector = found
        count = stage.entry.row_count
        # Stored values are data, not trusted types: anything malformed withholds this
        # entry as an invalid proof and never aborts the rest of the answer.
        if (
            type(position) is not int
            or type(count) is not int
            or not 0 < count <= membership.MAX_ROWS
            or not 0 <= position < count
        ):
            return "proof-invalid"
        ranges = membership.path_ranges(position, count)
        nodes: dict[tuple[int, int], object] = {}
        if ranges:
            for lo, hi, value in self.store.conn.execute(
                path_statement(len(ranges)),
                (entry_id, *(bound for pair in ranges for bound in pair)),
            ):
                nodes[(lo, hi)] = value
        if any(key not in nodes for key in ranges):
            return "proof-missing"
        if any(type(nodes[key]) is not bytes or len(nodes[key]) != 32 for key in ranges):
            return "proof-invalid"
        path = tuple(nodes[key].hex() for key in ranges)
        if not membership.verify(
            position=position,
            chunk_id=chunk_id,
            body_sha256=body,
            input_sha256=inputs,
            vector_sha256=vector,
            count=count,
            path=path,
            root_sha256=str(stage.entry.chunk_root_sha256),
        ):
            return "proof-invalid"
        return ManifestRow(chunk_id, position, body, inputs, vector, path)

    def recheck(self, hit: Hit) -> Hit | None:
        """A hit selected earlier, re-read at assembly: a deleted entry is ``not-live``; an
        index commit since selection is ``commit-during-read`` (``commit-in-flight`` while
        one is in progress); replaced content is ``not-accepted``; a mirror that is no
        longer the accepted bytes is ``mirror-changed``; a renamed entry is served under
        its new path. A withheld hit is not refilled."""
        from biblios.mirrors import MirrorInvalid, digest, read_mirror

        entry_id = hit.entry_id
        entry = self._entry(entry_id)
        record = None if entry is None else self.store.record(entry_id)
        category = None
        if entry is None:
            category = "not-live"
        elif record is None:
            category = "not-accepted"
        elif record.served_seq % 2:
            category = "commit-in-flight"
        elif record.served_seq != self._seq[entry_id]:
            category = "commit-during-read"
        elif (
            record.state != "accepted"
            or record.accepted_stage_sha256 != hit.stage_sha256
            or record.source_cas_id != entry.cas_id
        ):
            category = "not-accepted"
        else:
            try:
                data = read_mirror(self.shelf.mirror_path(entry_id), self.shelf.mirror_root)
            except MirrorInvalid:
                data = None
            if data is None or digest(data) != hit.mirror_sha256:
                category = "mirror-changed"
        if category is not None:
            # The reason a selected result is missing names the entry, even when an
            # earlier candidate of the same entry was withheld during the walk.
            held = self._withheld.setdefault(entry_id, [category, 0])
            held[0] = category
            held[1] += 1
            return None
        return hit if entry.path == hit.path else replace(hit, path=entry.path)

    def damaged(self, entry_id: str, status: str) -> None:
        """Preserve a repair observation without granting access to the payload."""
        if entry_id not in self._candidates:
            self._candidates[entry_id] = self._verify(entry_id)
        verified = self._candidates[entry_id]
        self._withhold(
            entry_id,
            verified
            if isinstance(verified, str)
            else _EVIDENCE_STATUS.get(status, "evidence-missing"),
        )

    def withhold_row(self, path: str) -> None:
        if self.rows.include:
            self.rows.incomplete = True
            tid = path.split("/")[1]
            record = self.shelf._entry(tid)
            if record and record.kind == "table":
                self._withhold(tid, "row-unavailable")

    def admit(self, evidence) -> bool:
        if not evidence.path:
            return False
        if evidence.path.startswith("rows/"):
            if self.rows.admit(evidence):
                return True
            self.withhold_row(evidence.path)
            return False
        entry_id = Path(evidence.path).stem
        result = self._authorize(entry_id, evidence.chunk_id, evidence, self._candidates)
        if result is None:
            return False
        entry, stage, _ = result
        self._approved[entry_id] = (entry.cas_id, stage.stage_sha256)
        return True

    def stale(self) -> bool:
        """A retry would send the whole original batch. Any changed input vetoes it."""
        if self.rows.approved and self.rows.stale():
            return True
        for entry_id, expected in self._approved.items():
            verified = self._verify(entry_id)
            if isinstance(verified, str):
                return True
            entry, _record, stage = verified
            if (entry.cas_id, stage.stage_sha256) != expected:
                return True
        return False

    def _authorize(self, entry_id: str, chunk_id: str, evidence, cache) -> tuple | None:
        if entry_id not in cache:
            cache[entry_id] = self._verify(entry_id)
        verified = cache[entry_id]
        if isinstance(verified, str):
            self._withhold(entry_id, verified)
            return None
        entry, record, stage = verified
        row = self._row(entry_id, chunk_id, stage)
        if isinstance(row, str):
            self._withhold(entry_id, row)
            return None
        refused = _evidence_refusal(evidence, entry_id, chunk_id, row)
        if refused is not None:
            self._withhold(entry_id, refused)
            return None
        again = self.store.record(entry_id)
        if again is None or again.served_seq != record.served_seq:
            self._withhold(entry_id, "commit-during-read")
            return None
        return entry, stage, row

    def hit(self, hit, status: RerankStatus, evidence) -> Hit | RowHit | None:
        # Palace expands returned paths under the recorded root. Route by
        # the logical path from the retrieval snapshot, including on copies.
        if evidence and evidence.path and evidence.path.startswith("rows/"):
            row_hit = self.rows.hit(hit, status, evidence)
            if row_hit is None:
                self.withhold_row(evidence.path)
            return row_hit
        if Path(hit.path).parent.parent.name == "rows" and not hit.path.endswith(".md"):
            return None
        entry_id = Path(hit.path).stem
        authorized = self._authorize(entry_id, hit.chunk_id, evidence, self._verified)
        if authorized is None:
            return None
        entry, stage, row = authorized
        body = evidence.body
        self._served.setdefault(
            entry_id,
            ServedStage(
                self.shelf.shelf_id,
                entry_id,
                stage.stage_sha256,
                stage.entry.mirror_sha256,
                str(stage.entry.content_sha256),
                stage.canonical,
            ),
        )
        return Hit(
            shelf_id=self.shelf.shelf_id,
            entry_id=entry_id,
            path=entry.path,
            heading=hit.heading,
            chunk=body,
            rrf_score=hit.rrf_score,
            bm25_score=hit.bm25_score,
            vec_distance=hit.vec_distance,
            rerank_score=hit.rerank_score,
            rerank_status=status,
            stage_sha256=stage.stage_sha256,
            mirror_sha256=stage.entry.mirror_sha256,
            content_sha256=str(stage.entry.content_sha256),
            manifest=row,
        )


def readable_mirror(shelf: Shelf, entry: Entry) -> tuple[str, str]:
    """Classify the entry's mirror from one read and return ``(text, state)``.

    Searchable and validated pending-reindex bytes are readable; every other state
    refuses with its class. The returned text is exactly the bytes classified.
    """
    from biblios.core import _source_issue
    from biblios.derived import read_derived
    from biblios.mirrors import (
        PENDING_REINDEX,
        SEARCHABLE,
        MirrorInvalid,
        read_mirror,
        validate_mirror,
    )
    from biblios.mirrors import digest as sha256

    store = read_derived(shelf.palace_store)
    if store is None:
        raise MirrorUnavailable("mirror-unavailable", entry.entry_id)
    try:
        record = store.record(entry.entry_id)
        if record is None or not record.converted:
            raise MirrorUnavailable("mirror-unavailable", entry.entry_id)
        if record.source_cas_id != entry.cas_id:
            raise MirrorUnavailable("pending-conversion", entry.entry_id)
        # An exchange during publication must never look like a direct user edit.
        if record.served_seq % 2:
            raise MirrorUnavailable("commit-in-flight", entry.entry_id)
        data = read_mirror(shelf.mirror_path(entry.entry_id), shelf.mirror_root)
        if store.record(entry.entry_id) != record:
            raise MirrorUnavailable("commit-during-read", entry.entry_id)
        if data is None:
            raise MirrorInvalid("mirror-missing")
        found = sha256(data)
        if found == record.mirror_sha256:
            if issue := _source_issue(shelf, store, entry, record):
                raise MirrorInvalid(issue)
            return data.decode("utf-8"), SEARCHABLE
        text = validate_mirror(data)
        refused = record.refused_for(found)
        if refused is not None:
            raise MirrorInvalid(refused)
        return text, PENDING_REINDEX
    except MirrorInvalid as error:
        raise MirrorUnavailable(error.code, entry.entry_id) from None
    except UnicodeDecodeError:
        raise MirrorUnavailable("mirror-unicode-invalid", entry.entry_id) from None
    finally:
        store.close()


class MirrorUnavailable(BibliosError):
    """An entry's mirror cannot be read in its current state; ``code`` is the class."""

    def __init__(self, code: str, entry_id: str) -> None:
        super().__init__(f"entry {entry_id} mirror unavailable: {code}")
        self.code = code


def read(shelf: Shelf, entry_id: str, *, page: int | None = None) -> Page:
    from biblios.mirrors import mirror_body

    entry = shelf.resolve(entry_id)
    text, state = readable_mirror(shelf, entry)
    return _page(entry, mirror_body(text), page=page, mirror_state=state)


def _page(entry: Entry, body: str, *, page: int | None, mirror_state: str = "searchable") -> Page:
    pages = page_sections(body) or [text for _heading, text in sections(body)]
    if page is None:
        return Page(entry, None, body, len(pages), mirror_state)
    if not 1 <= page <= len(pages):
        raise BibliosError(f"entry {entry.entry_id} has no page {page}")
    return Page(entry, page, pages[page - 1], len(pages), mirror_state)


def download(shelf: Shelf, entry_id: str) -> bytes:
    entry = shelf.resolve(entry_id)
    if entry.cas_id is None:
        raise BibliosError(f"entry {entry_id} is not a file")
    return cas.require_object(shelf.castle_root, entry.cas_id).read_bytes()
