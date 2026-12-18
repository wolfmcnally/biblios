"""Synthetic qualifying runs use persistent storage; disposable fixtures clean up normally."""

import os
import tempfile
from pathlib import Path

import pytest

# Synthetic fixture repositories commit and tag; those commits must never invoke the
# operator's personal signing (an inherited `commit.gpgsign` made fixture setup fail
# whenever the signing agent refused). Appended as command-scope Git configuration, which
# outranks every configuration file, so global, user and repository settings are untouched.
UNSIGNED_FIXTURE_GIT = (("commit.gpgsign", "false"), ("tag.gpgsign", "false"))


def unsigned_git_overlay(environ) -> dict[str, str]:
    """The variables that append the unsigned settings after any existing entries."""
    start = int(environ.get("GIT_CONFIG_COUNT", "0"))
    overlay = {"GIT_CONFIG_COUNT": str(start + len(UNSIGNED_FIXTURE_GIT))}
    for offset, (key, value) in enumerate(UNSIGNED_FIXTURE_GIT):
        overlay[f"GIT_CONFIG_KEY_{start + offset}"] = key
        overlay[f"GIT_CONFIG_VALUE_{start + offset}"] = value
    return overlay


@pytest.fixture(autouse=True)
def _unsigned_fixture_git(monkeypatch):
    for name, value in unsigned_git_overlay(os.environ).items():
        monkeypatch.setenv(name, value)


@pytest.fixture
def tmp_path():
    root = Path(__file__).resolve().parents[1] / ".kickoff" / "proof-runtime"
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="case-", dir=root) as directory:
        yield Path(directory)


# Targeted fixture isolation (Starter 1.12.0): keep ephemeral uv script virtualenvs and
# throwaway execution telemetry out of the machine's shared cache and state roots.
import atexit as _atexit  # noqa: E402
import os as _os  # noqa: E402
import shutil as _shutil  # noqa: E402
import tempfile as _tempfile  # noqa: E402
from pathlib import Path as _Path  # noqa: E402

ISOLATED_UV_CACHE_MARKER = "AGENTIC_STARTER_UV_SCRIPT_CACHE_ISOLATED"
TELEMETRY_DIR_ENV = "AGENTIC_STARTER_EXECUTION_TELEMETRY_DIR"


def isolate_fixture_execution_telemetry(
    environment: dict[str, str], runtime_root: _Path
) -> _Path | None:
    """Direct pytest runs keep fixture telemetry out of the machine's shared state root."""
    if environment.get(TELEMETRY_DIR_ENV):
        return None
    runtime_root.mkdir(parents=True, exist_ok=True)
    spool = _Path(_tempfile.mkdtemp(prefix="telemetry-", dir=runtime_root))
    environment[TELEMETRY_DIR_ENV] = str(spool)
    _atexit.register(_shutil.rmtree, spool, True)
    return spool


def isolate_fixture_uv_script_cache(
    environment: dict[str, str], runtime_root: _Path
) -> _Path | None:
    """Direct pytest runs keep ephemeral `uv run --script` virtualenvs out of shared cache."""
    if environment.get(ISOLATED_UV_CACHE_MARKER) or environment.get("PYTEST_XDIST_WORKER"):
        return None
    explicit = environment.get("UV_CACHE_DIR")
    if explicit:
        source = _Path(explicit).expanduser()
    elif environment.get("XDG_CACHE_HOME"):
        source = _Path(environment["XDG_CACHE_HOME"]).expanduser() / "uv"
    else:
        source = _Path.home() / ".cache" / "uv"
    runtime_root.mkdir(parents=True, exist_ok=True)
    overlay = _Path(_tempfile.mkdtemp(prefix="uv-script-cache-", dir=runtime_root))
    if source.is_dir():
        for entry in source.iterdir():
            if entry.name in ("environments-v2", ".lock", "CACHEDIR.TAG") or entry.name.startswith(
                ".tmp"
            ):
                continue
            try:
                (overlay / entry.name).symlink_to(entry)
            except OSError:
                continue
    (overlay / "environments-v2").mkdir(exist_ok=True)
    environment["UV_CACHE_DIR"] = str(overlay)
    environment[ISOLATED_UV_CACHE_MARKER] = "1"
    _atexit.register(_shutil.rmtree, overlay, True)
    return overlay


_ISOLATED_PROOF_RUNTIME = _Path(__file__).resolve().parents[1] / ".kickoff" / "proof-runtime"
isolate_fixture_execution_telemetry(_os.environ, _ISOLATED_PROOF_RUNTIME)
isolate_fixture_uv_script_cache(_os.environ, _ISOLATED_PROOF_RUNTIME)
