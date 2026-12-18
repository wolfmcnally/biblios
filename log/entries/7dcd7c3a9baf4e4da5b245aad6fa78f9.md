---
{"at": "2026-12-18T00:14:28.272457+00:00", "body_sha256": "a19c115143dac6aba397282176a2ea7ef56afb40d5f75f0870b700cfe9d7e5c1", "id": "7dcd7c3a9baf4e4da5b245aad6fa78f9", "previous": "47b66be3c8ad41fdbd446a68ffe44fff", "sequence": 2, "writer": "biblios-codex-live-tables"}
---
## 2026-12-18 00:14 — END (correction)

The indexing core and per-entry publication (`indexing-core-publication`)

The operator asked “I'd like you to add a brief to Biblios on your findings and recommendations for live tables.” The supporting file experiments reproduced lost search work on 0.7.0. The operator also directed “Obviously we want to fix any incidental bugs like that as we find them.”

Follow-up route

- I recommended a separate reviewed phase for a change to concurrent indexing and saved progress. I treated the instruction to fix incidental bugs as they arose as authority for this bounded inter-phase correction. The primary implemented and checked the fix directly. No formal planning or review was invoked. No phase reopened, no gate waived, no live tables implemented and no release made.

Files changed

- `briefs/live-tables.md`, `briefs/BRIEF.md` and `AGENTS.md` record and index the draft. It compares a serialized SQLite entry, one Markdown file and separate files. It proposes stable rows, conditional edits, replay, row search and visible catch-up. Its latency target awaits an end-to-end trial.
- `project/biblios/core.py` checks each prepared entry against its own observed revision. Discovery advances through complete revisions only. Named requests, refused intent and stage-only retries cannot consume unexamined work. Pending counts include earlier queued entries. Public signatures, persisted shapes and request digests stay intact. The comparison with the tag found 119 matching export names, all 110 inspectable callable signatures and six directly compared exception definitions unchanged. All 23 CLI argument sets and dispatch code matched.
- `project/biblios/cli.py`, `project/biblios/progress.py`, `project/examples/stack_demo.py`, `project/README.md` and `manual/src/{command_line,getting_started,shelves_and_stacks}.md` align status and recovery guidance with the actual API. The example uses callbacks to show active entries and maintained counts to describe shelf status.
- `project/tests/test_progress.py`, `project/tests/test_concurrency.py`, `tests/proof-plants.json` and the Biblios ledger and witnesses under `reports/test-governance/` cover late and unselected additions, a stale prepared sibling, previously queued work and a refused caller intent. All five regressions failed before correction. All five planted faults failed their checks and the restored code passed.
- `lessons/heavy-nyala.md` records two further observations of writable objects in disposable shelves. The process that changed the mode is unknown.

Build status

- A real delayed embedder and second thread reproduced a false current status and a missing hit through two ordinary retries on 0.7.0. The correction found the document on the first ordinary pass after reopen. A separate add after publication was the control. A multi-file copy and removal each kept the unselected sibling discoverable at a shared revision.
- Tagged 0.7.0 wrote clean, pending, omitted and user-edited shelves. The new code preserved source bytes, tags, edited mirrors and recorded operation replay. The old reader reopened all four. A pre-existing omission required an explicit sweep and just the missing document needed embedding. A rerun inside the synced checkout hit a Castle storage refusal before the changed code ran. A fresh local temporary-directory run passed both ways. Each version also completed the other's pending changes and read the other's seal with verified search hits and no changed files.
- The focused indexing set passed 124 tests, the CLI passed 27 and a two-shelf example showed active work and current status. The manual built and rendered with working search. The pinned admonition plugin reported a different mdBook build version. Headless Chrome reported display-link and allocator diagnostics but emitted readable desktop and narrow-screen views. `./bin/test --changed-from '@{upstream}'` widened to the full suite and passed all 689 tests without warnings on unchanged tree `75e4efaf97fc9e15767573210a20375c927341e740773215a7540252624b864e` (product `0001c23cd668b7d086534a2ca016b1bf59129a907a0c74a4c116d738812b9eb9`), including the two unrelated working-tree paths below.

Acceptance

- The observed regressions and compatibility checks are covered. Product judgment on live tables remains open. The experiments used deterministic local providers and cannot establish real provider latency or cost.

Delivery

- Commit and fast-forward push under the ordinary gate and custody rules. At close, unexpected edits in `lib/agentic_starter/test_runner.py` and `tests/conftest.py` are outside this work. Delivery is parked while that conflict remains. The bare `./bin/check all` follows the records. A changed tree must qualify again.

Remaining

- A cursor saved too far ahead by 0.7.0 needs an explicit reconciliation of known missing entries or a sweep when the set is unknown. Provider charges are possible. There is no automatic full scan on upgrade.

Lessons:
- Checking one file never establishes coverage of another. The pending-work tests now exercise actual search after reopen as well as status.
- Two observations added to heavy-nyala. Use local temporary storage for disposable compatibility shelves. Human disposition of the existing sync question remains open.
