"""Publish an empty shelf without replacing an existing directory or its access rules."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Never

from biblios.control import ConsumerError, sync_descriptor, sync_directory
from biblios.errors import BibliosError
from biblios.mirrors import _rename
from biblios.shelf import (
    CASTLE_DIR,
    MANIFEST_NAME,
    MIRROR_DIR,
    NAMESPACE_DIR,
    NAMESPACE_LOCK,
    PALACE_DIR,
)


def _refuse() -> Never:
    raise ConsumerError(
        "initialization-recovery-required", stage="binding", effect="recovery-required"
    )


def _inventory(path: Path, *, flush: bool = False) -> tuple:
    """An empty shelf is small. Verify every moved component before taking it back."""
    info = path.lstat()
    if stat.S_ISDIR(info.st_mode):
        value = [(p.name, _inventory(p, flush=flush)) for p in sorted(path.iterdir())]
        if flush:
            sync_directory(path)
    elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
        with path.open("rb") as stream:
            if flush:
                sync_descriptor(stream.fileno())
            value = hashlib.file_digest(stream, "sha256").hexdigest()
    else:
        _refuse()
    return info.st_ino, info.st_mode, value


def _name(stage: Path, inventory: tuple = ()) -> Path:
    # Bind private staging to the original directory and its own inode. A ready
    # name also binds the exact empty stores, even halfway through installation.
    inputs = stage.parent.stat().st_ino, stage.lstat().st_ino, inventory
    token = hashlib.sha256(json.dumps(inputs).encode()).hexdigest()
    return stage.with_name(f".biblios-init-{token}")


def _rollback(stage: Path) -> None:
    """Only uncommitted installation can be undone. Never adopt an unrelated directory."""
    root = stage.parent
    parts = {p.name: p for p in stage.iterdir()}
    moved = [p for p in root.iterdir() if p != stage]
    if MANIFEST_NAME not in parts or any(p.name in parts for p in moved):
        _refuse()
    parts.update((p.name, p) for p in moved)
    if parts.keys() != {
        CASTLE_DIR,
        MANIFEST_NAME,
        MIRROR_DIR,
        NAMESPACE_DIR,
        NAMESPACE_LOCK,
        PALACE_DIR,
    }:
        _refuse()
    info = stage.lstat()
    inventory = info.st_ino, info.st_mode, [(n, _inventory(p)) for n, p in sorted(parts.items())]
    if stage != _name(stage, inventory):
        _refuse()
    for path in moved:
        _rename(path, stage / path.name, "noreplace")
    sync_directory(stage)
    sync_directory(root)
    _rename(stage, _name(stage), "noreplace")
    sync_directory(root)


def _clear(root: Path, temp: Path) -> None:
    """Reclaim only an empty reservation or this directory's private staging tree."""
    entries = list(root.iterdir())
    if not entries:
        return
    if entries == [temp]:
        temp.rmdir()
    else:
        pending = [p for p in entries if p.name.startswith(".biblios-init-")]
        if len(pending) != 1 or any(p.name == MANIFEST_NAME for p in entries):
            raise BibliosError(f"shelf directory is not empty: {root}")
        stage = pending[0]
        if not stat.S_ISDIR(stage.lstat().st_mode):
            _refuse()
        private = _name(stage)
        if private != stage:
            _rollback(stage)
        elif len(entries) != 1:
            _refuse()
        shutil.rmtree(private)
    sync_directory(root)


@contextmanager
def _existing(root: Path) -> Iterator[Path]:
    """An existing destination can be a mount point. Install its children, manifest last."""
    temp = root / f".biblios-empty-{root.stat().st_ino}"
    _clear(root, temp)
    try:
        temp.mkdir(mode=0o700)
        private = _name(temp)
        _rename(temp, private, "noreplace")
        sync_directory(root)
        yield private
        ready = _name(private, _inventory(private, flush=True))
        _rename(private, ready, "noreplace")
        sync_directory(root)
        for path in list(ready.iterdir()):
            if path.name != MANIFEST_NAME:
                _rename(path, root / path.name, "noreplace")
        sync_directory(ready)
        sync_directory(root)
        _rename(ready / MANIFEST_NAME, root / MANIFEST_NAME, "noreplace")
    except BaseException:
        if not os.path.lexists(root / MANIFEST_NAME):
            _clear(root, temp)
        raise
    sync_directory(root)
    ready.rmdir()
    sync_directory(root)


@contextmanager
def staging(root: Path) -> Iterator[Path]:
    """No-replace rename elects one creator. Existing roots keep their own identity."""
    import fcntl

    if root.exists():
        descriptor = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with _existing(root) as stage:
                yield stage
        finally:
            os.close(descriptor)
        return

    # Stage the entire missing branch beside its first absent directory. A
    # competing creation cannot be replaced, even if it made an empty directory.
    first = root
    while not first.parent.exists():
        first = first.parent
    with tempfile.TemporaryDirectory(dir=first.parent, prefix=".biblios-new-") as temp:
        branch = Path(temp) / first.name
        stage = branch / root.relative_to(first)
        stage.mkdir(parents=True)
        yield stage
        _inventory(branch, flush=True)
        sync_directory(Path(temp))
        _rename(branch, first, "noreplace")
        sync_directory(Path(temp))
        sync_directory(first.parent)
