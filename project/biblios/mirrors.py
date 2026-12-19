"""User-owned mirrors: per-entry state, one validator and one non-destructive writer.

A mirror is the user's representation of an entry's bytes. Biblios indexes it, reports
its state per entry and never re-converts or discards it implicitly. Every change to a
mirror path goes through :func:`write_mirror` or :func:`retire_mirror`, which use an
atomic exchange or a no-replace rename, so bytes that Biblios has not verified as the
version it expected are never overwritten or deleted. Displaced and retired bytes are
kept under retained names; nothing here deletes them.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import errno
import hashlib
import json
import os
import re
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from biblios.control import ConsumerError, sync_descriptor, sync_directory
from biblios.derived import StatIdentity

if TYPE_CHECKING:
    from biblios.derived import DerivedRecord
    from biblios.entries import Entry

EDIT_CONVERTER = "biblios.mirror-edit"
"""The converter label recorded when the mirror's bytes came from a user, not a converter."""

SEARCHABLE = "searchable"
PENDING_REINDEX = "pending-reindex"
PENDING_CONVERSION = "pending-conversion"
ISOLATED = (
    "conversion-input-unverified",
    "conversion-source-mismatch",
    "mirror-missing",
    "mirror-unicode-invalid",
    "mirror-too-large",
    "mirror-path-unsafe",
    "mirror-unreadable",
)
POLICY_CLASSES = frozenset({"mirror-too-large"})
"""Classes found only against the pipeline's policy (its byte bound) when a mirror is
planned for indexing; recorded on the entry's derived record against the mirror digest
so status reports them without the policy."""

Lane = Literal["envelope", "consumer"]

# Drawbridge's exact front-matter recognition, applied after CR/CRLF normalisation.
_FRONT_MATTER = re.compile(r"^---\n(.*?)\n---\n?(.*)$", re.DOTALL)
_RETAINED = ".retained-"
_RETENTIONS = "mirror-retained"
# In the first format even a hand edit could carry a recorded digest.
EARLIER_RETENTION_SCHEMA = "biblios.mirror-retained/1"
RETENTION_SCHEMA = "biblios.mirror-retained/2"


@dataclass(frozen=True, slots=True)
class Provenance:
    """What Biblios knows, from its own records, about bytes it is about to retain.

    Every field that Biblios did not record is None: an unknown is never inferred.
    """

    store: Path
    """The Palace store whose ``mirror-retained`` directory holds the records."""
    reason: str
    """source-replaced, update, rollback, unconverted, removed, stray or staging."""
    source_cas_id: str | None
    """The source the entry's recorded conversion was made from, as Castle holds it."""
    recorded_mirror_sha256: str | None
    """The mirror digest that conversion recorded; differs from the retained digest when
    the user edited the mirror after it was last indexed."""
    operation_id: str | None
    revision: int | None
    """The namespace revision the retaining operation was admitted at."""
    incoming: tuple[str, str] | None = None
    """The source and digest of the new rendering, if this write stages one."""
    scratch: Path | None = None
    """Workspace on this binding, for private writes only."""


@dataclass(frozen=True, slots=True)
class MirrorState:
    """One converted entry's mirror as Biblios finds it now."""

    entry_id: str
    state: str
    digest: str | None
    """The sha256 of the bytes classified, or None when no regular file was read."""
    retained: int = 0
    """Retained displaced or retired files kept for this entry."""
    unattributed: int = 0
    """Retained files with no provenance record (an interruption between the two)."""

    @property
    def searchable(self) -> bool:
        return self.state == SEARCHABLE

    @property
    def isolated(self) -> bool:
        return self.state in ISOLATED


class MirrorInvalid(Exception):
    """Bytes refused by :func:`validate_mirror`; ``code`` is the class."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def lane_for(store: Path) -> Lane:
    """The consumer lane when the store declares a supplied representation."""
    from palace.index.embedder_config import embedder_config_path, load_embedder_config

    if not embedder_config_path(store).exists():
        return "envelope"
    return "consumer" if load_embedder_config(store).representation is not None else "envelope"


def _normalised(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def validate_mirror(data: bytes, *, max_bytes: int | None = None) -> str:
    """Return the text of valid mirror bytes, or raise :class:`MirrorInvalid`.

    Checks strict UTF-8 and the byte bound only. A front-matter header is never
    interpreted: after Castle admits an entry, Castle's metadata is the only authority
    and a mirror's header is ignored for every purpose (operator ruling, 2026-11-13).
    """
    try:
        text = data.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        raise MirrorInvalid("mirror-unicode-invalid") from None
    if max_bytes is not None and len(data) > max_bytes:
        raise MirrorInvalid("mirror-too-large")
    return text


_FIELD_KEY = re.compile(r"[^\W\d_][\w.-]{0,63}")
_HEADER = re.compile(r"\A---\n(.*?)\n---\n", re.DOTALL)
"""The front matter exactly as Palace recognises it, so a header Palace indexes as body
text is never also read here."""
CASTLE_KEYS = frozenset(
    {
        "name",
        "filename",
        "path",
        "media_type",
        "tags",
        "dates",
        "content_hash",
        "content_address",
        "cas_id",
        "byte_size",
        "size",
    }
)
"""Header keys naming an attribute Castle controls: never read from a mirror, never indexed
and never applied, so a header can neither copy nor override Castle's value."""


def attributed_fields(text: str, provenance: frozenset[str]) -> list[tuple[str, str]]:
    """The mirror header's searchable attributed metadata, in header order: each top-level
    key (a letter, then letters, digits, ``_``, ``.`` or ``-``) that is neither
    Castle-controlled nor declared converter provenance (both compared case-insensitively),
    whose value is a scalar, a date or a list of those, as one flattened line. A header
    that cannot be read as a YAML mapping contributes nothing; it is never an error."""
    import datetime

    import yaml

    match = _HEADER.match(text)
    if match is None:
        return []
    try:
        header = yaml.safe_load(match.group(1))
    except Exception:  # noqa: BLE001 - any unreadable header contributes nothing
        return []
    if not isinstance(header, dict):
        return []
    reserved = CASTLE_KEYS | {key.casefold() for key in provenance}
    scalars = (str, int, float, bool, datetime.date, datetime.time)
    fields = []
    for key, value in header.items():
        if not isinstance(key, str) or not _FIELD_KEY.fullmatch(key):
            continue
        if key.casefold() in reserved:
            continue
        items = value if isinstance(value, list) else [value]
        if not items or not all(isinstance(item, scalars) for item in items):
            continue
        rendered = (
            item.isoformat() if isinstance(item, (datetime.date, datetime.time)) else str(item)
            for item in items
        )
        line = " ".join(", ".join(rendered).split())
        if line:
            fields.append((key, line))
    return fields


def mirror_body(text: str) -> str:
    """The mirror's text after a leading front-matter block, which is removed unread."""
    match = _FRONT_MATTER.match(_normalised(text))
    return text if match is None else match.group(2)


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_mirror(path: Path, root: Path) -> bytes | None:
    """The regular file's bytes at ``path``, or None when absent.

    Raises :class:`MirrorInvalid` with ``mirror-path-unsafe`` for a symlink or a path
    resolving outside ``root``; such a file is never followed.
    """
    read = read_mirror_stat(path, root)
    return None if read is None else read[0]


def read_mirror_stat(path: Path, root: Path) -> tuple[bytes, StatIdentity | None] | None:
    """The file's bytes and the stat identity of the descriptor they were read from.

    The identity is taken from that descriptor before the read and must equal it after,
    so it describes exactly these bytes; a file written during the read gets None, which
    forces the next pass to hash it. None when the file is absent. An operating-system
    refusal to read it (permissions, I/O) is ``mirror-unreadable`` with that error as the
    cause, so one unreadable mirror isolates only its entry.
    """
    try:
        return _read_mirror_stat(path, root)
    except MirrorInvalid:
        raise
    except FileNotFoundError:
        return None
    except OSError as error:
        raise MirrorInvalid("mirror-unreadable") from error


def _read_mirror_stat(path: Path, root: Path) -> tuple[bytes, StatIdentity | None] | None:
    if path.is_symlink():
        raise MirrorInvalid("mirror-path-unsafe")
    if not path.exists():
        return None
    if not path.is_file() or not path.resolve().is_relative_to(root.resolve()):
        raise MirrorInvalid("mirror-path-unsafe")
    try:
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except FileNotFoundError:
        return None
    except OSError as error:
        if error.errno == errno.ELOOP:
            # Replaced by a symlink between the check and the open: never followed.
            raise MirrorInvalid("mirror-path-unsafe") from error
        raise
    with os.fdopen(descriptor, "rb") as handle:
        before = StatIdentity.from_result(os.fstat(handle.fileno()))
        data = handle.read()
        after = StatIdentity.from_result(os.fstat(handle.fileno()))
    return data, before if before == after else None


def retained_files(root: Path, entry_id: str) -> list[Path]:
    return sorted(root.glob(f"{entry_id}.md{_RETAINED}*"))


def retained_index(root: Path) -> dict[str, list[Path]]:
    """Every retained file under ``root`` by entry id, from one directory listing."""
    found: dict[str, list[Path]] = {}
    if not root.is_dir():
        return found
    for file in sorted(root.iterdir()):
        entry_id, separator, _ = file.name.partition(".md" + _RETAINED)
        if separator:
            found.setdefault(entry_id, []).append(file)
    return found


def retained_summary(store: Path, root: Path) -> tuple[int, int]:
    """Shelf-wide ``(retained, unattributed)`` counts, whether or not the entry is live."""
    files = [file for group in retained_index(root).values() for file in group]
    return len(files), _unattributed(store, files)


def retention_directory(store: Path, entry_id: str) -> Path:
    return store / _RETENTIONS / entry_id


def retention_record(store: Path, retained: Path) -> dict | None:
    """The provenance record of one retained file, or None when none was written."""
    entry_id = retained.name.split(".md" + _RETAINED, 1)[0]
    path = retention_directory(store, entry_id) / (retained.name + ".json")
    if not path.is_file():
        return None
    return json.loads(path.read_text())


def _unattributed(store: Path, files: list[Path]) -> int:
    return sum(1 for file in files if retention_record(store, file) is None)


def _sync_records(directory: Path) -> None:
    # Both the per-entry directory and its parent can be new on first retention.
    sync_directory(directory)
    sync_directory(directory.parent)
    sync_directory(directory.parent.parent)


def _sync_existing(path: Path, entry_id: str, store: Path) -> None:
    """Visible names on a retry do not prove the earlier flushes completed."""
    sync_directory(path.parent)
    records = retention_directory(store, entry_id)
    if records.is_dir():
        _sync_records(records)


def _record_retention(target: Path, entry_id: str, provenance: Provenance) -> None:
    """Persist the existing origin record before ordinary retention or after a
    recoverable, fixed-name cancellation. The record alone proves no file moved.
    """
    sync_directory(target.parent)
    directory = retention_directory(provenance.store, entry_id)
    directory.mkdir(parents=True, exist_ok=True)
    document = {
        "schema": RETENTION_SCHEMA,
        "entry_id": entry_id,
        "retained": target.name,
        "mirror_sha256": target.name.rsplit("-", 1)[1],
        "source_cas_id": provenance.source_cas_id,
        "recorded_mirror_sha256": provenance.recorded_mirror_sha256,
        "reason": provenance.reason,
        "operation_id": provenance.operation_id,
        "revision": provenance.revision,
    }
    path = directory / (target.name + ".json")
    partial = path.with_suffix(".tmp")
    with partial.open("w") as stream:
        json.dump(document, stream, sort_keys=True)
        stream.flush()
        sync_descriptor(stream.fileno())
    os.replace(partial, path)
    _sync_records(directory)


def classify(
    entry: Entry,
    record: DerivedRecord | None,
    *,
    mirror_path: Path,
    mirror_root: Path,
    lane: Lane,
    granularity_ns: int,
    retained: tuple[Path, ...] = (),
    store: Path | None = None,
) -> MirrorState | None:
    """The state of one entry's mirror from its derived record and the file's stat.

    None for an entry with no recorded conversion. An unchanged, non-racy stat identity
    decides without reading the bytes; otherwise the mirror is read once and hashed.
    ``retained`` is the entry's retained files, from one listing the caller made.
    """
    if record is None or not record.converted:
        return None
    unattributed = 0 if store is None else _unattributed(store, list(retained))
    state = _classify(entry, record, mirror_path, mirror_root, lane, granularity_ns)
    return MirrorState(entry.entry_id, state[0], state[1], len(retained), unattributed)


def _classify(
    entry: Entry,
    record: DerivedRecord,
    path: Path,
    root: Path,
    lane: Lane,
    granularity_ns: int,
) -> tuple[str, str | None]:
    current = record.source_cas_id == entry.cas_id
    if (
        current
        and record.stat is not None
        and record.stat.unchanged(
            StatIdentity.of(path), recorded_ns=record.recorded_ns, granularity_ns=granularity_ns
        )
        and not path.is_symlink()
    ):
        return SEARCHABLE, record.mirror_sha256
    try:
        data = read_mirror(path, root)
    except MirrorInvalid as error:
        return error.code, None
    if data is None:
        # No mirror for replaced source data is ordinary conversion work. A current
        # conversion with no mirror is missing, and is never reconverted.
        return ("mirror-missing" if current else PENDING_CONVERSION), None
    found = digest(data)
    if not current:
        # Replacing a file is a new ingestion: the previous mirror is kept under a
        # retained name when the new data is converted (``digest`` names those bytes).
        return PENDING_CONVERSION, found
    if found == record.mirror_sha256:
        return SEARCHABLE, found
    try:
        validate_mirror(data)
    except MirrorInvalid as error:
        return error.code, found
    return record.refused_for(found) or PENDING_REINDEX, found


# ---- the non-destructive writer -------------------------------------------------------


@dataclass(frozen=True, slots=True)
class WriteOutcome:
    path: Path
    digest: str
    retained: tuple[Path, ...] = ()
    """Files the write kept under retained names: displaced or conflicting bytes."""


_SWAP = 2  # RENAME_SWAP (macOS) / RENAME_EXCHANGE (Linux)
_NOREPLACE_DARWIN = 4  # RENAME_EXCL
_NOREPLACE_LINUX = 1  # RENAME_NOREPLACE
_AT_FDCWD = -100


def _libc() -> ctypes.CDLL:
    return ctypes.CDLL(ctypes.util.find_library("c") or None, use_errno=True)


def _rename(source: Path, target: Path, flag: str) -> None:
    """Rename with an atomic flag: ``swap`` or ``noreplace``; never a plain replace."""
    try:
        libc = _libc()
        if sys.platform == "darwin":
            function = libc.renamex_np
            function.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
            value = _SWAP if flag == "swap" else _NOREPLACE_DARWIN
            result = function(os.fsencode(source), os.fsencode(target), value)
        elif sys.platform.startswith("linux"):
            function = libc.renameat2
            function.argtypes = [
                ctypes.c_int,
                ctypes.c_char_p,
                ctypes.c_int,
                ctypes.c_char_p,
                ctypes.c_uint,
            ]
            value = _SWAP if flag == "swap" else _NOREPLACE_LINUX
            result = function(_AT_FDCWD, os.fsencode(source), _AT_FDCWD, os.fsencode(target), value)
        else:
            raise AttributeError(sys.platform)
    except AttributeError:
        raise ConsumerError("mirror-write-unsupported", stage="index") from None
    if result != 0:
        code = ctypes.get_errno()
        if code in (errno.ENOTSUP, errno.EINVAL, errno.ENOSYS, errno.EXDEV):
            raise ConsumerError("mirror-write-unsupported", stage="index")
        raise OSError(code, os.strerror(code), str(source))


def retained_path(entry_root: Path, entry_id: str, label: str, data_digest: str) -> Path:
    """The fixed retained name an operation chose in advance (``label`` unique to it), so
    an interruption after the rename is found by one keyed lookup, never a scan."""
    return entry_root / f"{entry_id}.md{_RETAINED}{label}-{data_digest}"


def record_retention_once(target: Path, entry_id: str, provenance: Provenance) -> None:
    """Write ``target``'s provenance record if the retaining operation was interrupted
    between its rename and the record; an existing record is never rewritten."""
    if retention_record(provenance.store, target) is None:
        _record_retention(target, entry_id, provenance)
    else:
        _sync_existing(target, entry_id, provenance.store)


def _retain(
    file: Path,
    entry_root: Path,
    entry_id: str,
    provenance: Provenance,
    label: str | None = None,
) -> Path:
    """Move ``file`` to a unique retained name with a no-replace rename.
    With ``label`` the name is the fixed :func:`retained_path`, and one
    already present refuses ``mirror-retention-failed`` (nothing is replaced)."""
    data_digest = digest(file.read_bytes())
    if label is not None:
        target = retained_path(entry_root, entry_id, label, data_digest)
        try:
            _rename(file, target, "noreplace")
        except FileExistsError:
            raise ConsumerError(
                "mirror-retention-failed", stage="index", effect="recovery-required"
            ) from None
        _record_retention(target, entry_id, provenance)
        return target
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    for counter in range(1000):
        name = f"{entry_id}.md{_RETAINED}{stamp}-{counter}-{data_digest}"
        target = entry_root / name
        record = retention_directory(provenance.store, entry_id) / (name + ".json")
        if any(
            p.exists(follow_symlinks=False) for p in (target, record, record.with_suffix(".tmp"))
        ):
            continue
        # The generated name cannot be recovered from the stage. Persist its
        # provenance while the displaced bytes still occupy the known path.
        _record_retention(target, entry_id, provenance)
        try:
            _rename(file, target, "noreplace")
        except FileExistsError:
            record.unlink()
            sync_directory(record.parent)
            continue
        sync_directory(target.parent)
        return target
    raise ConsumerError("mirror-retention-failed", stage="index", effect="recovery-required")


def _stage(path: Path, data: bytes, provenance: Provenance) -> Path:
    """Only put complete bytes at the entry's exchange name."""
    from biblios.cleanup import mirror_output

    partial = path.with_suffix(".partial")
    if partial.is_symlink():
        raise ConsumerError("artifact-outside-domain", stage="index")
    with mirror_output(provenance.scratch or provenance.store, path.parent) as (writing, stream):
        stream.write(data)
        stream.flush()
        sync_descriptor(stream.fileno())
        _rename(writing, partial, "noreplace")
    return partial


def _staging(provenance: Provenance, reason: str = "staging-discarded") -> Provenance:
    """Only an identified incoming conversion can own staged bytes."""
    source, recorded = provenance.incoming or (None, None)
    return Provenance(
        provenance.store, reason, source, recorded, provenance.operation_id, provenance.revision
    )


def _discard_own(partial: Path, entry_id: str, provenance: Provenance) -> None:
    """Move an unused staging file to a retained name; never delete it.

    Comparing bytes and then deleting is not atomic: a writer holding the file open, or
    one that renamed over it, would lose its bytes. Retention keeps whatever is there.
    """
    if partial.exists() and not partial.is_symlink():
        _retain(partial, partial.parent, entry_id, _staging(provenance))


def _retain_interrupted(path: Path, entry_id: str, provenance: Provenance) -> tuple[Path, ...]:
    """Keep a staging file an interrupted write left behind, before anything else.

    After a crash between an exchange and its retention, the staging name holds the
    displaced bytes, the version ``provenance`` describes (or an edit that intervened).
    """
    partial = path.with_suffix(".partial")
    if partial.is_symlink():
        raise ConsumerError("artifact-outside-domain", stage="index")
    if not partial.exists():
        return ()
    # Before the exchange the incoming rendering can be here. Afterward it
    # can be the displaced mirror. Attribute only an exact match.
    found = digest(partial.read_bytes())
    if found != provenance.recorded_mirror_sha256:
        provenance = _staging(provenance)
    recorded = found == provenance.recorded_mirror_sha256
    interrupted = Provenance(
        provenance.store,
        "interrupted-write",
        provenance.source_cas_id if recorded else None,
        provenance.recorded_mirror_sha256 if recorded else None,
        provenance.operation_id,
        provenance.revision,
    )
    return (_retain(partial, path.parent, entry_id, interrupted),)


def _check_exchange(path: Path, expected: str, provenance: Provenance) -> None:
    """Check the displaced bytes even on a restart just after the swap."""
    partial = path.with_suffix(".partial")
    if partial.is_symlink():
        raise ConsumerError("artifact-outside-domain", stage="index")
    if digest(partial.read_bytes()) != expected:
        _rename(partial, path, "swap")
        _discard_own(partial, path.stem, provenance)
        raise ConsumerError("mirror-changed-concurrently", stage="index")


def finish_mirror(
    path: Path, provenance: Provenance, *, expected: str | None = None
) -> tuple[Path, ...]:
    """Finish an interrupted exchange without writing over any more recent edit."""
    if expected is not None and path.with_suffix(".partial").exists():
        _check_exchange(path, expected, provenance)
    retained = _retain_interrupted(path, path.stem, provenance)
    _sync_existing(path, path.stem, provenance.store)
    return retained


def discard_staged(path: Path, data: bytes, provenance: Provenance) -> tuple[Path, ...]:
    """Move a mirror Biblios created and never published to a retained name.

    Used when an operation fails after creating a new mirror. Nothing is deleted: a user
    who edited or reopened the new file keeps those bytes in the retained version.
    """
    if path.is_symlink() or not path.is_file():
        return ()
    return (_retain(path, path.parent, path.stem, _staging(provenance)),)


def write_mirror(
    path: Path, data: bytes, *, expected: str | None, provenance: Provenance
) -> WriteOutcome:
    """Put ``data`` at ``path`` without losing bytes Biblios did not verify.

    ``expected=None`` creates and refuses if anything exists. ``expected`` set exchanges
    atomically and keeps the displaced bytes; if they differ from ``expected`` the
    exchange is undone and ``mirror-changed-concurrently`` is raised. A path that already
    holds exactly ``data`` is a completed write (resume). ``provenance`` describes the
    bytes expected at ``path``; it is recorded for each file this write retains.
    """
    entry_id = path.stem
    if path.is_symlink():
        raise ConsumerError("artifact-outside-domain", stage="index")
    path.parent.mkdir(parents=True, exist_ok=True)
    wanted = digest(data)
    if path.is_file() and digest(path.read_bytes()) == wanted:
        return WriteOutcome(path, wanted, finish_mirror(path, provenance, expected=expected))
    kept = _retain_interrupted(path, entry_id, provenance)
    partial = _stage(path, data, provenance)
    if expected is None:
        try:
            _rename(partial, path, "noreplace")
        except FileExistsError:
            _discard_own(partial, entry_id, provenance)
            raise ConsumerError("mirror-changed-concurrently", stage="index") from None
        sync_directory(path.parent)
        return WriteOutcome(path, wanted, kept)
    try:
        _rename(partial, path, "swap")
    except FileNotFoundError:
        _discard_own(partial, entry_id, provenance)
        raise ConsumerError("mirror-changed-concurrently", stage="index") from None
    _check_exchange(path, expected, provenance)
    moved = _retain(partial, path.parent, entry_id, provenance)
    return WriteOutcome(path, wanted, (*kept, moved))


def retire_mirror(
    path: Path,
    *,
    provenance: Provenance,
    expected: str | None = None,
    label: str | None = None,
) -> Path | None:
    """Move a mirror out of the indexed name with a no-replace rename; never delete it.

    With ``expected``, only exactly those bytes are retired: the moved bytes are checked
    after the rename, and bytes written meanwhile are put back at the path (or, when the
    path was taken again, kept retained) and refuse ``mirror-changed-concurrently``."""
    if path.is_symlink():
        raise ConsumerError("artifact-outside-domain", stage="index")
    if not path.exists():
        _sync_existing(path, path.stem, provenance.store)
        return None
    target = _retain(path, path.parent, path.stem, provenance, label)
    if expected is None or digest(target.read_bytes()) == expected:
        return target
    try:
        _rename(target, path, "noreplace")
    except FileExistsError:
        raise ConsumerError(
            "mirror-changed-concurrently", stage="index", effect="recovery-required"
        ) from None
    sync_directory(path.parent)
    raise ConsumerError("mirror-changed-concurrently", stage="index")
