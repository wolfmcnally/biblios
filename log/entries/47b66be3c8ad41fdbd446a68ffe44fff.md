---
{"at": "2026-12-18T00:14:20.479186+00:00", "body_sha256": "e1e096cac88830e87a43cfde7b5be3821ab06c2697b25026cb8633bba10b1009", "id": "47b66be3c8ad41fdbd446a68ffe44fff", "previous": null, "sequence": 1, "writer": "biblios-codex-live-tables"}
---
## 2026-12-18 00:14 — END — METHODOLOGY Backward compatibility for released Biblios

The operator requested “Biblios is no longer greenfield. So make sure any bug fixes don't break compatibility. If it *is* still marked greenfield in its consitutional documents, that needs to be updated.” The second hard rule still required direct replacement and prohibited compatibility work.

Scope and result

- Replaced that rule and its catalog references in `AGENTS.md`. Superseded `policies/greenfield-until-released.md` with `policies/backward-compatibility.md`. Updated `policies/docs.md` and `policies/simplicity-and-consolidation.md`.
- Aligned `README.md`, `project/README.md` and `project/RELEASE.md`. Took the shipped 0.7.0 contract and its supported upgrades as the baseline. Bug fixes preserve existing callers, CLI behavior, configuration and shelves. An incompatible change needs a separate operator decision with a transition plan. No new release, stability designation, expanded legacy support or migration.
- Searched constitutional files, catalogs, role instructions, briefs, plans, code, tests, queues and release guidance for greenfield status, replacement instructions and freedom to break pre-release contracts. Retained historical records, prior configuration decisions, template discussion and the planner's use of “greenfield” for a new directory. None grants authority to break a released Biblios contract.

Primary self-check

- Independent review was not applicable — primary one-shot methodology work. The indexing correction has its own follow-up record. Existing phase records remain unchanged.
- The first changed-path run had 688 passes and one failure comparing the two transfer commands' same-checkout refusals. Both expected refusals arrived. The test did not retain the differing bytes. An isolated reproduction found identical refusals, while eight of twelve concurrent pairs differed only by leading uv lock notices. Adding one such notice to one side reproduced the exact failed comparison.
- Under the operator's direction to fix incidental bugs, corrected the comparison in `tests/test_multioperator.py`. It removes only those leading lock notices, retaining the full CLI diagnostic. A controlled warning still failed the check. A learn-only change to the actual refusal failed under the witness tool, which restored the original program and confirmed the test passed. Recorded the modified proof in `tests/proof-plants.json`, `reports/test-governance/biblios-ledger.jsonl` and `reports/test-governance/biblios-witnesses.jsonl`. This is the only extension beyond the compatibility documentation in this record.
- Verified the constitutional references, public guidance and policy catalog. The focused compatibility probes used tagged 0.7.0 in both directions. Format, lint and test governance passed. `./bin/test --changed-from '@{upstream}'` widened to the full suite and passed all 689 tests without warnings on unchanged tree `75e4efaf97fc9e15767573210a20375c927341e740773215a7540252624b864e` (product `0001c23cd668b7d086534a2ca016b1bf59129a907a0c74a4c116d738812b9eb9`), including the two unrelated working-tree paths below.

Acceptance

- Objective checks cover the constitutional change and existing callers. No new human-only acceptance step.

Delivery

- Commit and fast-forward push under the ordinary gate and custody rules. At close, unexpected edits in `lib/agentic_starter/test_runner.py` and `tests/conftest.py` are outside this work. Delivery is parked while that conflict remains. The bare `./bin/check all` follows the records. A changed tree must qualify again.

Lessons:
- Compare the CLI's own refusal after accounting for known launcher output. Settled in the test, including a witnessed mismatch. A single captured Boolean result could not identify which bytes differed in the original run.
