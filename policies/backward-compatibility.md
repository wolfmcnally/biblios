# Policy: Backward compatibility

Biblios has external users. As of 2026-12-17 the operator ended the greenfield rule. The baseline is the latest published contract, including earlier supported callers, data and upgrade paths. The scope of the 1.0.0 change to the 0.7.3 baseline is recorded below. Carry the supported contract forward with each release. A pre-1.0 version number grants no exception.

## Preserve the released contract

- Keep existing Python calls, typed requests and results, defaults, CLI arguments and machine-readable output working. Preserve documented behavior, configuration, operation replay and error handling. A bug fix restores intended behavior even when a caller can observe the correction.
- Keep supported shelves readable and usable. Preserve source bytes, names, metadata, user-edited mirrors, history, seals and recovery records. Protect an old shelf against data loss, unexpected provider work and silent changes to the meaning of saved state.
- Prefer additive changes. Keep internal refactors simple where no released caller, stored data or documented workflow depends on the old implementation. Support only real compatibility needs.

## Authorized retention change for 1.0.0

On 2026-12-18 the operator directed that “Biblios should always do full excision of removed data with cleanup of index and castle bytes when no longer referenced.” They chose “Purge on every shelf” and “Purge old versions in batches”. This replaces the earlier retention rule only for future removals and edits through Biblios, including on shelves made by supported older releases.

- A successful removal permanently excises the selected entry or row, dependent links, selected history, last-owned attachments and derived data. Independent owners keep their data. Require exclusive custody of affected stores, check surviving references and refuse unsafe or incomplete cleanup. Ordinary Castle callers retain their own deletion contract.
- Replace current values immediately. Suppress stale content from new reads, results and new embedding or scoring requests, including retries. Batch erasure of unneeded former versions and obsolete indexes in the background. Expose pending work, failures and recovery after reopening. Withdrawing a searchable column preserves its source.
- Opening or upgrading alone authorizes no purge of previously removed data. Preserve unrelated data, seals, operation identities, conflict detection and replay of unaffected requests. Redact results that would restore or disclose excised data. A cleanup interrupted after commitment must be recoverable and must never be reported as complete until checked.
- Explain the irreversible change before adoption. Retention outside managed shelf storage, prior disclosures, physical media and independent backups are outside the guarantee. Document how to preserve a separate copy, coordinate reader upgrades and verify recovery using disposable examples.

## Check changes against existing users

Exercise the affected contract as an existing caller would. For a persistence change or a fix that interprets saved state differently, exercise data written by a supported release or a faithful fixture, including reopen and recovery where relevant. Check the result as well as the ability to open the data. Document any repair an operator must request and its costs.

A bug fix must preserve compatibility. If an incompatible change is needed, isolate it and obtain an explicit operator decision on scope, timing and the transition before implementing it. Document affected versions, caller changes, data preservation, recovery and verification. Record that decision with the work. Prior unsupported formats stay outside the baseline unless support is explicitly added.
