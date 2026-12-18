# Policy: Backward compatibility

Biblios has external users. As of 2026-12-17 the operator ended the greenfield rule. The current baseline is the contract shipped in 0.7.3, including earlier supported callers, data and upgrade paths. Carry the supported contract forward with each release. A pre-1.0 version number grants no exception.

## Preserve the released contract

- Keep existing Python calls, typed requests and results, defaults, CLI arguments and machine-readable output working. Preserve documented behavior, configuration, operation replay and error handling. A bug fix restores intended behavior even when a caller can observe the correction.
- Keep supported shelves readable and usable. Preserve source bytes, names, metadata, user-edited mirrors, history, seals and recovery records. Protect an old shelf against data loss, unexpected provider work and silent changes to the meaning of saved state.
- Prefer additive changes. Keep internal refactors simple where no released caller, stored data or documented workflow depends on the old implementation. Support only real compatibility needs.

## Check changes against existing users

Exercise the affected contract as an existing caller would. For a persistence change or a fix that interprets saved state differently, exercise data written by a supported release or a faithful fixture, including reopen and recovery where relevant. Check the result as well as the ability to open the data. Document any repair an operator must request and its costs.

A bug fix must preserve compatibility. If an incompatible change is needed, isolate it and obtain an explicit operator decision on scope, timing and the transition before implementing it. Document affected versions, caller changes, data preservation, recovery and verification. Record that decision with the work. Prior unsupported formats stay outside the baseline unless support is explicitly added.
